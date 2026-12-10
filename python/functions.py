"""
General-purpose helpers shared across the MS_ML project.

Currently contains:
  * OpenTargets target-disease association helpers (GraphQL API + local-bulk
    parquet backend). Moved here from Statistics_tools.py.
"""

import os
import xml.etree.ElementTree as ET   # load expat before RDKit Draw: its ChemDraw lib exports XML_* and corrupts a later parse
import numpy as np
import pandas as pd

from tqdm import tqdm


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# OpenTargets — target-disease association scores
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

_OT_URL = 'https://api.platform.opentargets.org/api/v4/graphql'


def _ot_session():
    """Build a requests.Session with retries — mirrors the pattern used in the
    PubChem cell. Cached on the function attribute so repeated calls re-use it."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    if not hasattr(_ot_session, '_s'):
        s = requests.Session()
        s.mount('https://', HTTPAdapter(max_retries=Retry(
            total=5, backoff_factor=1.0,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=['POST'],
        )))
        _ot_session._s = s
    return _ot_session._s


def _ot_post(query, variables, timeout=20):
    r = _ot_session().post(_OT_URL,
                           json={'query': query, 'variables': variables},
                           timeout=timeout)
    r.raise_for_status()
    payload = r.json()
    if payload.get('errors'):
        raise RuntimeError(payload['errors'])
    return payload['data']


def _ot_resolve_target_id(gene_symbol):
    """gene symbol → Ensembl target id (None if no hit)."""
    q = '''query ($q: String!) {
      search(queryString: $q, entityNames:["target"]) { hits { id name entity } }
    }'''
    hits = _ot_post(q, {'q': gene_symbol})['search']['hits']
    return hits[0]['id'] if hits else None


def _ot_get_target_diseases(ensembl_id, size=30):
    """Top-`size` associated diseases for one Ensembl target id."""
    q = '''query ($id: String!, $size: Int!) {
      target(ensemblId: $id) {
        id approvedSymbol approvedName
        associatedDiseases(page: {index: 0, size: $size}) {
          count
          rows {
            score
            datatypeScores { id score }
            disease { id name therapeuticAreas { name } }
          }
        }
      }
    }'''
    return _ot_post(q, {'id': ensembl_id, 'size': size})['target']


_OT_DATATYPES = ['genetic_association', 'genetic_literature', 'somatic_mutation',
                 'animal_model', 'rna_expression', 'affected_pathway',
                 'literature', 'known_drug']


def get_opentarget_disease_score(df, gene_col='gene', top_n=30, verbose=True,
                                  ot_root=None):
    """
    For each gene symbol in ``df[gene_col]``, return the top-N associated
    diseases with overall + per-datatype association scores, one row per
    (gene, disease) pair.

    Two modes:
      * ``ot_root=None`` (default): query OpenTargets' GraphQL API. Suitable
        for ≤ a few hundred genes. Sends only the gene symbols; no project
        data leaves.
      * ``ot_root='/path/to/opentarget'``: read from a local bulk dump,
        scaling to thousands of genes in seconds. The folder must contain
        these subdirs (downloaded from https://platform.opentargets.org/downloads):
            target/                              (Targets core)
            disease/                             (Diseases core)
            association_overall_indirect/        (Associations - indirect)
            association_by_datatype_indirect/    (Associations - indirect, by data type)

    :param df df: dataframe with a column of gene symbols (HGNC / approved-symbol).
    :param str gene_col: name of the column holding gene symbols.
    :param int top_n: number of diseases to keep per target (sorted by overall score).
    :param bool verbose: print a [skip] line for unresolved symbols.
    :param str ot_root: if set, read from local bulk dump instead of the API.

    :return df: long-format with columns
        target_symbol | target_id | target_name | disease_name | disease_id |
        overall_score | genetic_association | genetic_literature | somatic_mutation |
        animal_model | rna_expression | affected_pathway | literature | known_drug |
        therapeutic_areas
    """
    if ot_root is not None:
        return _get_ot_score_local(df, gene_col, top_n, verbose, ot_root)

    # All networking helpers are local closures so this stays autoreload-safe
    # (a module-level ``_ot_session`` sometimes goes stale when superreload
    # patches in-place — see CLAUDE.md verify-changes note).
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    URL = 'https://api.platform.opentargets.org/api/v4/graphql'
    session = requests.Session()
    session.mount('https://', HTTPAdapter(max_retries=Retry(
        total=5, backoff_factor=1.0,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=['POST'],
    )))

    def _post(q, v, timeout=20):
        r = session.post(URL, json={'query': q, 'variables': v}, timeout=timeout)
        r.raise_for_status()
        payload = r.json()
        if payload.get('errors'):
            raise RuntimeError(payload['errors'])
        return payload['data']

    def _resolve(g):
        q = '''query ($q: String!) {
          search(queryString: $q, entityNames:["target"]) { hits { id } }
        }'''
        hits = _post(q, {'q': g})['search']['hits']
        return hits[0]['id'] if hits else None

    def _diseases(eid, size):
        q = '''query ($id: String!, $size: Int!) {
          target(ensemblId: $id) {
            id approvedSymbol approvedName
            associatedDiseases(page: {index: 0, size: $size}) {
              count
              rows {
                score
                datatypeScores { id score }
                disease { id name therapeuticAreas { name } }
              }
            }
          }
        }'''
        return _post(q, {'id': eid, 'size': size})['target']

    genes = list(pd.Series(df[gene_col]).dropna().astype(str).unique())
    rows = []
    for gene in tqdm(genes, desc='OpenTargets targets'):
        try:
            tid = _resolve(gene)
            if not tid:
                if verbose:
                    print(f'  [skip] no Ensembl id for {gene!r}')
                continue
            t = _diseases(tid, size=top_n)
        except Exception as e:
            if verbose:
                print(f'  [skip] {gene!r}: {type(e).__name__} {e}')
            continue
        for r in t['associatedDiseases']['rows']:
            ds = {d['id']: d['score'] for d in r['datatypeScores']}
            rows.append({
                'target_symbol':       t['approvedSymbol'],
                'target_id':           t['id'],
                'target_name':         t['approvedName'],
                'disease_name':        r['disease']['name'],
                'disease_id':          r['disease']['id'],
                'overall_score':       r['score'],
                'genetic_association': ds.get('genetic_association', 0.0),
                'somatic_mutation':    ds.get('somatic_mutation', 0.0),
                'animal_model':        ds.get('animal_model', 0.0),
                'rna_expression':      ds.get('rna_expression', 0.0),
                'affected_pathway':    ds.get('affected_pathway', 0.0),
                'literature':          ds.get('literature', 0.0),
                'known_drug':          ds.get('known_drug', 0.0),
                'therapeutic_areas':   '|'.join(ta['name'] for ta in r['disease']['therapeuticAreas']),
            })
    return pd.DataFrame(rows)


def _get_ot_score_local(df, gene_col, top_n, verbose, ot_root):
    """
    Local-bulk backend for :func:`get_opentarget_disease_score`. Reads parquet
    files with predicate pushdown so we only pull rows for the user's genes —
    even on the full 4.7 GB association dump it returns in a few seconds.
    """
    genes = list(pd.Series(df[gene_col]).dropna().astype(str).unique())
    if verbose:
        print(f'> local OT lookup for {len(genes):,} unique gene symbols')

    # 1) Symbol → Ensembl id via the Targets core dataset (push the symbol filter into parquet)
    targets_meta = pd.read_parquet(
        os.path.join(ot_root, 'target'),
        columns=['id', 'approvedSymbol', 'approvedName'],
        filters=[('approvedSymbol', 'in', genes)],
    ).rename(columns={'id': 'target_id', 'approvedSymbol': 'target_symbol',
                      'approvedName': 'target_name'})
    if verbose:
        missing = sorted(set(genes) - set(targets_meta['target_symbol']))
        print(f'  matched {len(targets_meta):,} / {len(genes):,} symbols'
              + (f'   (e.g. unmatched: {missing[:5]} …)' if missing else ''))
    if targets_meta.empty:
        return pd.DataFrame()
    target_ids = list(targets_meta['target_id'])

    # 2) Overall associations — filter by targetId at parquet read time
    overall = pd.read_parquet(
        os.path.join(ot_root, 'association_overall_indirect'),
        columns=['diseaseId', 'targetId', 'associationScore', 'evidenceCount'],
        filters=[('targetId', 'in', target_ids)],
    ).rename(columns={'targetId': 'target_id', 'diseaseId': 'disease_id',
                      'associationScore': 'overall_score',
                      'evidenceCount': 'evidence_count'})

    # 3) Top-N diseases per target by overall score — done before the per-datatype
    #    join so the pivot only happens on the rows we'll keep.
    overall = (overall.sort_values('overall_score', ascending=False)
                      .groupby('target_id', sort=False).head(top_n))

    # 4) Per-datatype scores, filtered by (target, disease) we kept above
    keep_pairs = set(zip(overall['target_id'], overall['disease_id']))
    dt_long = pd.read_parquet(
        os.path.join(ot_root, 'association_by_datatype_indirect'),
        columns=['diseaseId', 'targetId', 'aggregationValue', 'associationScore'],
        filters=[('targetId', 'in', target_ids)],
    ).rename(columns={'targetId': 'target_id', 'diseaseId': 'disease_id',
                      'aggregationValue': 'datatype', 'associationScore': 'score'})
    dt_long = dt_long[
        list(map(lambda tup: tup in keep_pairs,
                 zip(dt_long['target_id'], dt_long['disease_id'])))
    ]
    dt_wide = (dt_long.pivot_table(index=['target_id', 'disease_id'],
                                    columns='datatype', values='score',
                                    fill_value=0.0)
                      .reset_index())

    # 5) Disease metadata (name + therapeutic-area EFO ids)
    disease_meta = pd.read_parquet(
        os.path.join(ot_root, 'disease'),
        columns=['id', 'name', 'therapeuticAreas'],
        filters=[('id', 'in', list(overall['disease_id'].unique()))],
    ).rename(columns={'id': 'disease_id', 'name': 'disease_name'})
    # Map therapeutic-area EFO ids → human-readable names within the same dataset
    ta_meta = pd.read_parquet(
        os.path.join(ot_root, 'disease'), columns=['id', 'name'],
    )
    id2name = dict(zip(ta_meta['id'], ta_meta['name']))
    def _ta_to_str(lst):
        # `lst` can be None, list, or numpy array (truthy-check is ambiguous on np.array)
        if lst is None:
            return ''
        return '|'.join(id2name.get(x, x) for x in lst)
    disease_meta['therapeutic_areas'] = disease_meta['therapeuticAreas'].apply(_ta_to_str)
    disease_meta = disease_meta.drop('therapeuticAreas', axis=1)

    # 6) Stitch
    out = (overall
           .merge(dt_wide, on=['target_id', 'disease_id'], how='left')
           .merge(targets_meta, on='target_id', how='left')
           .merge(disease_meta, on='disease_id', how='left'))

    # 7) Make sure every datatype column exists, in the canonical order, then reorder
    for c in _OT_DATATYPES:
        if c not in out.columns:
            out[c] = 0.0
    cols = (['target_symbol', 'target_id', 'target_name',
             'disease_name', 'disease_id', 'overall_score']
            + _OT_DATATYPES + ['therapeutic_areas'])
    return out[[c for c in cols if c in out.columns]].reset_index(drop=True)


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Proteomics data loading + MS-recency filtering
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

def load_proteomics_data(
    raw_proteomics_path,
    clean_proteomics_path,
    drop_plates=('Plate12', 'Plate15', 'Plate23'),
    mode='serac',
    collections=('AJ', 'AK'),
    verbose=True,
):
    """
    Load a raw proteomics table + its metadata table, then filter the raw rows
    to the latest/selected screen per compound with the noisy plates removed.
    Returns ``(df_raw, MS)``.

    The raw side is identical across data tranches; only the metadata recipe
    differs, switched by ``mode``:

      * ``mode='serac'`` (default) — clean CDD MS export. Drop ``CDD Number``,
        keep ``Source == 'SERAC'``, parse the screen date, and for compounds
        screened more than once keep only the latest-dated row (one per
        ``Molecule Name``). Join key:
        ``MSData - Proteomics activities: Molecule-Batch ID``.
      * ``mode='cddvault'`` — CDD Vault export. Rename ``SMILES`` → ``smiles``
        and keep only the ``collections`` of interest (drops PROTACs).
        Join key: ``Batch Molecule-Batch ID``.

    Common to both: read the raw table with the exact float parse
    (``float_precision='round_trip'``: the default parser reads a plain-decimal
    p below ~1e-17 as 0), split ``MoleculeBatchID``
    (``SRB-0000385-001``) into ``compound`` + ``batch``, drop ``drop_plates``
    by ``MSPlate`` (a GLOBAL rule — never per-gene), then keep only the
    molecule-batches present in the metadata table.

    :param str raw_proteomics_path: raw per-(compound, gene) CSV; needs
        ``MoleculeBatchID`` and ``MSPlate`` columns.
    :param str clean_proteomics_path: metadata CSV (schema depends on ``mode``).
    :param list drop_plates: plate IDs removed from the raw table before filtering.
    :param str mode: ``'serac'`` or ``'cddvault'`` — selects the metadata recipe.
    :param list collections: ``cddvault`` mode only — Collections to keep.
    :param bool verbose: print aggregate diagnostics (counts, shapes) — no
        per-compound rows are printed.

    :return: ``(df_raw, MS)`` — filtered raw table and the metadata table.
    """
    # --- Raw table (common to all tranches) ---
    df_raw = pd.read_csv(raw_proteomics_path, float_precision='round_trip')
    if mode == 'cddvault':
        # Database export names this column 'unique'; match the earlier tranche.
        df_raw = df_raw.rename(columns={'unique': 'uniquecontrast'})
    parts = df_raw['MoleculeBatchID'].str.split('-', n=2, expand=True)
    df_raw['compound'] = parts[0] + '-' + parts[1]   # 'SRB-0000385'
    df_raw['batch']    = parts[2]                    # '001'

    # --- Metadata table (recipe depends on `mode`) ---
    if mode == 'serac':
        MS = pd.read_csv(clean_proteomics_path).drop(['CDD Number'], axis=1)
        MS = MS[MS['MSData - Proteomics activities: Source'] == 'SERAC']
        MS['MSData - Proteomics activities: Date'] = pd.to_datetime(
            MS['MSData - Proteomics activities: Date'])
        # If a compound is tested multiple times, keep only the latest date.
        MS = MS.sort_values('MSData - Proteomics activities: Date',
                            ascending=False).reset_index()
        MS = MS.groupby('Molecule Name').first().reset_index()
        batch_col = 'MSData - Proteomics activities: Molecule-Batch ID'
    elif mode == 'cddvault':
        MS = pd.read_csv(clean_proteomics_path).rename(columns={'SMILES': 'smiles'})
        # Collections filtering deliberately dropped — PROTAC removal is now done upstream
        # via the AJ/AK-filtered serac_df; the inner merge with serac_df downstream will
        # drop anything not in those collections. Lets this mode work on stripped Vault
        # exports that lack the Collections column (e.g. the 20260529 tranche).
        # The `collections` arg above is kept for backwards compat but is now unused.
        # Join-key column varies across Vault exports — auto-detect.
        _batch_candidates = ['Batch Molecule-Batch ID', 'Molecule-Batch ID',
                             'MSData - Proteomics activities: Molecule-Batch ID']
        batch_col = next((c for c in _batch_candidates if c in MS.columns), None)
        assert batch_col is not None, (
            f"no Molecule-Batch ID column found in {clean_proteomics_path}; "
            f"expected one of {_batch_candidates}")
    else:
        raise ValueError(f"mode must be 'serac' or 'cddvault', got {mode!r}")

    if verbose:
        print(f'> mode={mode} | MS rows: {len(MS):,} | join key: {batch_col}')
        if mode == 'serac':
            print('>', MS['Molecule Name'].nunique(), 'unique compounds')
            print('> Ligase(s)', list(MS['MSData - Proteomics activities: Ligase'].unique()))
            print('> Cellline', list(MS['MSData - Proteomics activities: Cell line'].unique()))
        else:
            print('> Collections kept:', list(collections))

    # --- Drop noisy plates (GLOBAL rule) + keep only molecule-batches in MS ---
    df_raw = df_raw[~df_raw['MSPlate'].isin(list(drop_plates))]
    df_raw = df_raw[df_raw['MoleculeBatchID'].isin(MS[batch_col])]
    if verbose:
        print('> df_raw dim:', df_raw.shape)

    return df_raw, MS


def keep_latest_batch_per_compound(df_raw, compound_col='compound',
                                   batch_col='batch', date_col='date',
                                   verbose=True):
    """
    Collapse a per-(compound, gene) raw table to a single screen per compound.

    Two rules, applied in priority order **within each compound**:

      1. **Latest batch wins** — if a compound was screened under more than one
         batch number (e.g. ``001`` and ``002``), keep only the rows of the
         highest batch number.
      2. **Latest date breaks ties** — if the surviving (highest) batch was
         screened on more than one date (the "same batch measured twice" case),
         keep only the rows from the most recent ``date_col``.

    All rows of the single winning ``(batch, date)`` screen are kept — every
    gene row and every plate replicate of that screen survives; replicate
    aggregation happens downstream, not here. Batch is coerced to a number for
    ranking (non-numeric batches rank below numeric ones).

    :param df df_raw: per-(compound, gene) table; needs ``compound_col``,
        ``batch_col`` and ``date_col``.
    :param str compound_col: compound id column.
    :param str batch_col: batch column (``'001'``, ``'002'``, …); coerced to
        numeric for ranking.
    :param str date_col: screen-date column (datetime-like / parseable).
    :param bool verbose: print aggregate before/after counts — no per-compound
        rows are printed.
    :return: row subset of ``df_raw`` (original columns, index reset).
    """
    d = df_raw.copy()
    # Rank keys (non-numeric batch -> -1 so a real batch always wins).
    d['_batch_n'] = pd.to_numeric(d[batch_col], errors='coerce').fillna(-1)
    d['_date'] = pd.to_datetime(d[date_col], errors='coerce')

    # Rule 1: highest batch number per compound.
    d['_win_batch'] = d.groupby(compound_col)['_batch_n'].transform('max')
    d = d[d['_batch_n'] == d['_win_batch']]

    # Rule 2: among the surviving batch, the latest date per compound.
    d['_win_date'] = d.groupby(compound_col)['_date'].transform('max')
    d = d[d['_date'] == d['_win_date']]

    out = (d.drop(columns=['_batch_n', '_date', '_win_batch', '_win_date'])
             .reset_index(drop=True))
    if verbose:
        print(f'> latest-batch/date filter: {len(df_raw):,} -> {len(out):,} rows '
              f'| {df_raw[compound_col].nunique():,} -> {out[compound_col].nunique():,} '
              f'compounds')
    return out


def collapse_ms_latest_measurement(MS, compound_col='compound', date_col='date',
                                   verbose=True):
    """
    Collapse the MS metadata table to one row per compound, keeping the **latest
    measurement** but stamping it with the compound's **earliest** screen date.

    For a compound screened across several tranches, the most recent screen is
    the one we trust (``ndown`` / ``activity`` from the latest ``date_col`` row),
    but it is attributed to the date the compound was *first* screened — so
    tranche/cohort grouping counts the compound when it first appeared.

    Example — ``SRB1`` with ``(ndown=3, 2026-06-01)`` and ``(ndown=5, 2026-06-16)``
    collapses to a single row ``(ndown=5, date=2026-06-01)``.

    All other columns (``origin``, ``activity``, …) come from the latest-dated
    row; only ``date_col`` is overwritten with the earliest date.

    :param df MS: MS metadata, one row per (compound, tranche).
    :param str compound_col: compound id column.
    :param str date_col: screen-date column (datetime-like / parseable).
    :param bool verbose: print aggregate before/after counts.
    :return: one row per compound (original columns, index reset).
    """
    d = MS.copy()
    d[date_col] = pd.to_datetime(d[date_col], errors='coerce')
    earliest = d.groupby(compound_col)[date_col].min()                 # first-seen date
    out = (d.sort_values(date_col)                                     # latest measurement
             .drop_duplicates(compound_col, keep='last')
             .reset_index(drop=True))
    out[date_col] = out[compound_col].map(earliest)                    # stamp earliest date
    if verbose:
        print(f'> MS collapse (latest measurement, earliest date): '
              f'{len(MS):,} -> {len(out):,} rows '
              f'| {MS[compound_col].nunique():,} compounds')
    return out


def plot_activity_rate_by_tranche(MS, date_col='date', activity_col='activity',
                                  silent_label='Silent', colors=None,
                                  annotate=True, ax=None, dpi=150):
    """
    Bar plot of per-tranche MS activity rate = fraction of compounds that are
    ACTIVE (``activity != silent_label``), one bar per screening tranche, ordered
    chronologically by date.

    Expects the unified MS table, one row per compound-tranche, e.g.::

        compound      ndown  origin       activity      date
        SRB-0000385   3.0    MS20260429   Low (2-10)    2026-04-29

    Tranches are grouped by ``date`` (parsed to datetime, sorted ascending). Each
    bar shows the activity rate (%) inside and the compound count ``n`` on top.

    :param df MS: unified MS metadata (compound | ndown | origin | activity | date).
    :param str date_col: tranche-date column (parsed with ``pd.to_datetime``).
    :param str activity_col: categorical activity column; auto-falls back to the
        first column containing 'activity' if ``activity_col`` is absent.
    :param str silent_label: the inactive label (everything else counts as active).
    :param list colors: per-bar colours (extended/truncated to the #tranches).
    :param bool annotate: draw rate-inside + n-on-top labels.
    :param ax: optional matplotlib axes; created if None.
    :param int dpi: figure resolution (only used when ``ax`` is None; default 150).
    :return: ``(ax, summary)`` — axes and a per-tranche DataFrame
        (``date, n, n_active, activity_rate``).
    """
    import matplotlib.pyplot as plt

    df = MS.copy()
    if activity_col not in df.columns:
        activity_col = next((c for c in df.columns if 'activity' in c.lower()),
                            activity_col)
    df[date_col] = pd.to_datetime(df[date_col])

    summary = (df.groupby(date_col)
                 .agg(n=(activity_col, 'size'),
                      n_active=(activity_col, lambda s: int((s != silent_label).sum())))
                 .reset_index()
                 .sort_values(date_col))
    summary['activity_rate'] = summary['n_active'] / summary['n']

    labels = [d.strftime('%Y-%m-%d') for d in summary[date_col]]
    rates  = summary['activity_rate'].values
    ns     = summary['n'].values

    if colors is None:
        colors = ['#ff0051', 'pink', 'lightblue', '#0003fb', 'purple']
    colors = (list(colors) * (len(rates) // len(colors) + 1))[:len(rates)]

    if ax is None:
        _, ax = plt.subplots(dpi=dpi, figsize=(1.6 * len(rates) + 1, 5))
    bars = ax.bar(labels, rates, width=0.8, color=colors, edgecolor='black')

    # clean "nice barplot" aesthetics (despine + light horizontal grid)
    for sp in ('top', 'right', 'left'):
        ax.spines[sp].set_visible(False)
    ax.spines['bottom'].set_color('grey')
    ax.set_axisbelow(True)
    ax.yaxis.grid(True, color='#EEEEEE')
    ax.set_ylim(0, 1.05)
    ax.set_ylabel('activity rate (fraction active)')
    ax.set_title('MS activity rate by tranche')

    if annotate:
        for bar, r, n in zip(bars, rates, ns):
            x = bar.get_x() + bar.get_width() / 2
            ax.text(x, r / 2, f'{r:.1%}', ha='center', va='center', fontsize=9,
                    weight='bold', color='black',
                    bbox=dict(facecolor='white', alpha=0.6, edgecolor='none'))
            ax.text(x, r + 0.015, f'n={n:,}', ha='center', va='bottom',
                    fontsize=8, color='#333')
    plt.setp(ax.get_xticklabels(), rotation=45, ha='right')
    return ax, summary


def plot_activity_composition_over_time(
        MS, date_col='date', activity_col='activity',
        cats=('Silent', 'Single (1)', 'Low (2-10)', 'Medium (11-25)', 'High (>25)'),
        colors=None,
        silent_label='Silent', show_rate_line=True, dpi=150, ax=None):
    """
    100%-stacked area of MS activity-category composition across screening tranches
    (x = tranche date) — the "shift toward signal" view. Right-axis labels = the
    categories; each x-tick shows the date with the compound count ``n=`` beneath;
    an optional bold line tracks the activity rate (non-silent share).

    Expects the unified MS table, one row per compound-tranche::

        compound      ndown  origin       activity      date
        SRB-0000385   3.0    MS20260429   Low (2-10)    2026-04-29

    :param df MS: unified MS metadata.
    :param str date_col: tranche-date column (parsed with ``pd.to_datetime``).
    :param str activity_col: categorical activity column; auto-falls back to the
        first column containing 'activity'.
    :param cats: category order, BOTTOM → TOP of the stack.
    :param colors: per-category fill colours — a list (positional, same order as
        ``cats``, recycled if shorter) OR a dict ``{category: colour}``. ``None``
        (default) keeps the built-in earth-tone palette.
    :param str silent_label: inactive label (used for the activity-rate line).
    :param bool show_rate_line: overlay the non-silent activity-rate line.
    :param int dpi: figure resolution (only used when ``ax`` is None; default 150).
    :param ax: optional matplotlib axes.
    :return: ``(ax, summary)`` — axes and a per-tranche DataFrame indexed by date
        with an ``n`` column and one share column per category.
    """
    import matplotlib.pyplot as plt
    _DEFAULT_COLORS = ('#d8cdbf', '#c9b79a', '#88a06a', '#d99a3a', '#b8412f')
    cats = list(cats)
    if colors is None:
        colors = list(_DEFAULT_COLORS)
    elif isinstance(colors, dict):
        colors = [colors.get(c, '#cccccc') for c in cats]      # map by category; grey fallback
    else:
        colors = list(colors)
    colors = [colors[i % len(colors)] for i in range(len(cats))]   # match length / recycle

    df = MS.copy()
    if activity_col not in df.columns:
        activity_col = next((c for c in df.columns if 'activity' in c.lower()),
                            activity_col)
    df[date_col] = pd.to_datetime(df[date_col])

    grp   = df.groupby(date_col)
    dates = sorted(grp.groups)
    ns    = [len(grp.get_group(d)) for d in dates]
    shares = np.zeros((len(cats), len(dates)))
    for j, d in enumerate(dates):
        vc  = grp.get_group(d)[activity_col].value_counts(normalize=True)
        col = np.array([vc.get(c, 0.0) for c in cats])
        shares[:, j] = col / col.sum() if col.sum() else col

    if ax is None:
        _, ax = plt.subplots(figsize=(1.8 * len(dates) + 3, 5.5), dpi=dpi)
    ax.stackplot(dates, shares, colors=colors, labels=cats,
                 edgecolor='white', linewidth=0.6)

    if show_rate_line:
        rate = 1 - shares[cats.index(silent_label)]
        ax.plot(dates, rate, color='#5b2a86', lw=3.5, marker='o', ms=5,
                label='activity rate (non-silent)')

    ax.set_ylim(0, 1); ax.set_xlim(min(dates), max(dates))
    ax.set_yticks([0, .25, .5, .75, 1])
    ax.set_yticklabels(['0%', '25%', '50%', '75%', '100%'])
    ax.set_ylabel('share'); ax.set_xlabel('MS tranche')
    ax.set_xticks(dates)
    ax.set_xticklabels([f'{pd.Timestamp(d):%Y-%m-%d}\nn={n:,}'
                        for d, n in zip(dates, ns)])
    ax.set_title('A shift toward signal — MS activity composition over tranches',
                 fontsize=13)

    # right-axis category labels at each band's mid-height in the LAST tranche
    last = shares[:, -1]; mids = np.cumsum(last) - last / 2
    axr = ax.twinx(); axr.set_ylim(0, 1); axr.set_yticks(mids)
    axr.set_yticklabels([c.upper() for c in cats]); axr.tick_params(length=0)

    ax.legend(loc='upper left', bbox_to_anchor=(1.28, 1.0), frameon=False, fontsize=8)

    summary = pd.DataFrame(shares.T, index=[pd.Timestamp(d) for d in dates], columns=cats)
    summary.insert(0, 'n', ns); summary.index.name = date_col
    return ax, summary


def plot_activity_composition_bars(
        MS, date_col='date', activity_col='activity',
        cats=('Silent', 'Single (1)', 'Low (2-10)', 'Medium (11-25)', 'High (>25)'),
        colors=None, silent_label='Silent',
        annotate=True, min_pct_label=3.0, min_label_h_frac=0.03,
        show_n=True, dpi=150, ax=None):
    """
    Stacked **vertical bars** of MS activity composition, one bar per screening
    tranche. Unlike :func:`plot_activity_composition_over_time` (which normalises
    every tranche to 100 % and hides how many compounds each holds), here the
    **bar height is the compound count** ``n`` — so the absolute scale is visible
    — while each activity segment is annotated with its **within-tranche
    proportion** (per-segment counts live in the returned ``summary``). Same
    categories / colour palette as the area view.

    Expects the unified MS table, one row per compound-tranche::

        compound      ndown  origin       activity      date
        SRB-0000385   3.0    MS20260429   Low (2-10)    2026-04-29

    :param df MS: unified MS metadata.
    :param str date_col: tranche-date column (parsed with ``pd.to_datetime``).
    :param str activity_col: categorical activity column; auto-falls back to the
        first column containing 'activity'.
    :param cats: category order, BOTTOM → TOP of each bar.
    :param colors: per-category colours — a positional list (same order as
        ``cats``, recycled if shorter) OR a dict ``{category: colour}``. ``None``
        keeps the built-in palette (shared with the area view).
    :param str silent_label: inactive label (only used to label the activity rate).
    :param bool annotate: write each segment's proportion (%) inside it.
    :param float min_pct_label: skip the in-segment label below this share (%) to
        avoid clutter on thin slices.
    :param float min_label_h_frac: also skip a label when its segment is shorter
        than this fraction of the y-axis — i.e. too thin to fit text without
        overlapping (small tranches); those counts stay in ``summary``.
    :param bool show_n: print the non-silent activity rate + ``n=`` atop each bar.
    :param int dpi: figure resolution (only used when ``ax`` is None; default 150).
    :param ax: optional matplotlib axes.
    :return: ``(ax, summary)`` — axes and a per-tranche DataFrame indexed by date
        with an ``n`` column and one **count** column per category.
    """
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    _DEFAULT_COLORS = ('#d8cdbf', '#c9b79a', '#88a06a', '#d99a3a', '#b8412f')
    cats = list(cats)
    if colors is None:
        colors = list(_DEFAULT_COLORS)
    elif isinstance(colors, dict):
        colors = [colors.get(c, '#cccccc') for c in cats]      # map by category; grey fallback
    else:
        colors = list(colors)
    colors = [colors[i % len(colors)] for i in range(len(cats))]   # match length / recycle

    df = MS.copy()
    if activity_col not in df.columns:
        activity_col = next((c for c in df.columns if 'activity' in c.lower()),
                            activity_col)
    df[date_col] = pd.to_datetime(df[date_col])

    grp   = df.groupby(date_col)
    dates = sorted(grp.groups)
    ns    = np.array([len(grp.get_group(d)) for d in dates])
    counts = np.zeros((len(cats), len(dates)))
    for j, d in enumerate(dates):
        vc = grp.get_group(d)[activity_col].value_counts()
        counts[:, j] = [vc.get(c, 0) for c in cats]
    # within-tranche shares (column-normalised counts) — for the in-bar labels
    col_tot = counts.sum(axis=0)
    shares  = np.divide(counts, col_tot, out=np.zeros_like(counts),
                        where=col_tot > 0)

    if ax is None:
        _, ax = plt.subplots(figsize=(1.6 * len(dates) + 3, 5.5), dpi=dpi)
    x = np.arange(len(dates))
    y_top = ns.max() * 1.12                                    # axis top; sets the fit threshold
    bottom = np.zeros(len(dates))
    for i, c in enumerate(cats):
        ax.bar(x, counts[i], bottom=bottom, color=colors[i], label=c,
               edgecolor='white', linewidth=0.6, width=0.8)
        if annotate:
            for j in range(len(dates)):
                # label only slices that clear the share floor AND are tall enough to fit text
                if (shares[i, j] * 100 >= min_pct_label
                        and counts[i, j] >= min_label_h_frac * y_top):
                    ax.text(x[j], bottom[j] + counts[i, j] / 2,
                            f'{shares[i, j]:.0%}',
                            ha='center', va='center', fontsize=8, color='black',
                            path_effects=[pe.withStroke(linewidth=2, foreground='white')])
        bottom += counts[i]

    if show_n:
        rate = 1 - shares[cats.index(silent_label)]            # non-silent share per tranche
        for j in range(len(dates)):
            ax.text(x[j], ns[j], f'{rate[j]:.0%} active\nn={ns[j]:,}',
                    ha='center', va='bottom', fontsize=8.5, fontweight='bold')

    ax.set_ylim(0, y_top)
    ax.set_ylabel('compounds (n)'); ax.set_xlabel('MS tranche')
    ax.set_xticks(x)
    ax.set_xticklabels([f'{pd.Timestamp(d):%Y-%m-%d}' for d in dates])
    ax.set_title('MS activity composition by tranche — bar height = compound count',
                 fontsize=13)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    # legend top→bottom = stack top→bottom (High first), so it reads like the bars
    h, l = ax.get_legend_handles_labels()
    ax.legend(h[::-1], l[::-1], loc='upper left', bbox_to_anchor=(1.02, 1.0),
              frameon=False, fontsize=8)

    summary = pd.DataFrame(counts.T, index=[pd.Timestamp(d) for d in dates], columns=cats)
    summary.insert(0, 'n', ns); summary.index.name = date_col
    return ax, summary


def plot_activity_area_absolute(
        MS, date_col='date', activity_col='activity',
        cats=('Silent', 'Single (1)', 'Low (2-10)', 'Medium (11-25)', 'High (>25)'),
        colors=None, cumulative=True, annotate_total=True,
        show_rate_line=True, silent_label='Silent', rate_color='#1d3557',
        dpi=150, ax=None):
    """
    **Absolute** (count, not 100%-normalised) stacked area of MS activity
    composition across tranches — the "growing library" view. With
    ``cumulative=True`` (default) each band is the running count of compounds
    screened up to a tranche, so the stack grows monotonically; a dotted
    **TOTAL** boundary with a marker per tranche traces the height and the total
    is annotated at the first and last tranche. Styled after the editorial
    template (cream ground, earth palette, horizontal gridlines, bottom legend
    with a dotted TOTAL swatch).

    Expects the unified MS table, one row per compound-tranche (see
    :func:`plot_activity_composition_over_time`). With the upstream
    ``collapse_ms_latest_measurement`` each compound sits in its first-seen
    tranche, so the cumulative curve is the library size over time.

    :param df MS: unified MS metadata.
    :param str date_col: tranche-date column (parsed with ``pd.to_datetime``).
    :param str activity_col: categorical activity column; auto-falls back to the
        first column containing 'activity'.
    :param cats: category order, BOTTOM → TOP of the stack.
    :param colors: per-category colours — positional list OR ``{category: colour}``
        dict OR ``None`` for the built-in earth-tone template palette.
    :param bool cumulative: stack the running total across tranches (template
        look); ``False`` plots each tranche's own counts.
    :param bool annotate_total: label the total at the first/last tranche.
    :param bool show_rate_line: overlay the per-tranche non-silent activity rate
        on a right-hand 0–100% axis (same definition as the area view; computed
        per tranche, not cumulatively, so the trend isn't flattened by the first
        large tranche).
    :param str silent_label: inactive label (the rate is the non-silent share).
    :param str rate_color: colour of the activity-rate line / right axis.
    :param int dpi: figure resolution (only used when ``ax`` is None; default 150).
    :param ax: optional matplotlib axes.
    :return: ``(ax, summary)`` — axes and a per-tranche DataFrame indexed by date
        with an ``n`` (= column total, cumulative if set) column and one count
        column per category.
    """
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    _TEMPLATE_COLORS = ('#b0492f', '#7f9b6b', '#5c5147', '#c9bca0', '#d99a3a')
    _BG, _TOTAL_C, _GRID = 'white', '#2b2b2b', '#e6e6e6'
    cats = list(cats)
    if colors is None:
        colors = list(_TEMPLATE_COLORS)
    elif isinstance(colors, dict):
        colors = [colors.get(c, '#cccccc') for c in cats]
    else:
        colors = list(colors)
    colors = [colors[i % len(colors)] for i in range(len(cats))]

    df = MS.copy()
    if activity_col not in df.columns:
        activity_col = next((c for c in df.columns if 'activity' in c.lower()),
                            activity_col)
    df[date_col] = pd.to_datetime(df[date_col])

    grp   = df.groupby(date_col)
    dates = sorted(grp.groups)
    counts = np.zeros((len(cats), len(dates)))
    for j, d in enumerate(dates):
        vc = grp.get_group(d)[activity_col].value_counts()
        counts[:, j] = [vc.get(c, 0) for c in cats]
    per_tranche = counts.copy()                                # raw per-tranche, for the rate line
    if cumulative:
        counts = counts.cumsum(axis=1)                         # running library size per band
    totals = counts.sum(axis=0)
    x = np.arange(len(dates))

    if ax is None:
        _, ax = plt.subplots(figsize=(1.3 * len(dates) + 4, 5.5), dpi=dpi)
    fig = ax.get_figure()
    fig.patch.set_facecolor(_BG); ax.set_facecolor(_BG)
    ax.set_axisbelow(True)
    ax.grid(axis='y', color=_GRID, linewidth=1.0)

    ax.stackplot(x, counts, colors=colors, labels=cats,
                 edgecolor='white', linewidth=0.7)
    # dotted TOTAL boundary + a marker per tranche
    ax.plot(x, totals, color=_TOTAL_C, lw=1.4, linestyle=(0, (1, 1)),
            marker='o', ms=4, mfc=_TOTAL_C, mec=_TOTAL_C, zorder=5)
    if annotate_total:
        # tuck totals just below their markers so they clear the rate-line labels
        for j in (0, len(dates) - 1):
            ax.annotate(f'{int(totals[j]):,}', (x[j], totals[j]),
                        textcoords='offset points', xytext=(0, -13), va='top',
                        ha='center', fontsize=11, fontweight='bold', color=_TOTAL_C,
                        path_effects=[pe.withStroke(linewidth=3, foreground=_BG)])

    ax.set_xlim(x[0], x[-1]); ax.set_ylim(0, totals.max() * 1.12)
    ax.set_xticks(x)
    ax.set_xticklabels([f'{pd.Timestamp(d):%Y-%m-%d}' for d in dates])
    ax.set_ylabel('compounds (cumulative n)' if cumulative else 'compounds (n)')
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.plot([0, 1], [1, 1], transform=ax.transAxes, color='black', lw=0.8,
            clip_on=False, zorder=6)                            # editorial top rule

    # per-tranche non-silent activity rate on a right-hand 0–100% axis
    if show_rate_line:
        pt_tot = per_tranche.sum(axis=0)
        rate = 1 - np.divide(per_tranche[cats.index(silent_label)], pt_tot,
                             out=np.zeros_like(pt_tot), where=pt_tot > 0)
        axr = ax.twinx()
        axr.set_ylim(0, 1); axr.set_xlim(ax.get_xlim())
        axr.plot(x, rate, color=rate_color, lw=3, marker='o', ms=5, zorder=7)
        for j in range(len(dates)):                            # label each dot with its rate
            axr.annotate(f'{rate[j]:.0%}', (x[j], rate[j]),
                         textcoords='offset points', xytext=(0, 9),
                         ha='center', fontsize=9, fontweight='bold',
                         color=rate_color, zorder=8,
                         path_effects=[pe.withStroke(linewidth=3, foreground=_BG)])
        axr.set_yticks([0, .25, .5, .75, 1])
        axr.set_yticklabels(['0%', '25%', '50%', '75%', '100%'])
        axr.set_ylabel('per tranche activity rate (non-silent)', color=rate_color)
        axr.tick_params(axis='y', colors=rate_color, length=0)
        for s in axr.spines.values():
            s.set_visible(False)

    # bottom legend: category swatches + dotted TOTAL box + the rate line
    handles = [Patch(facecolor=colors[i], label=c.upper()) for i, c in enumerate(cats)]
    handles.append(Line2D([0], [0], marker='s', markersize=10, linestyle='none',
                          markerfacecolor='none', markeredgecolor=_TOTAL_C,
                          label='TOTAL'))
    if show_rate_line:
        handles.append(Line2D([0], [0], color=rate_color, lw=3, marker='o', ms=5,
                              label='activity rate (non-silent)'))
    ax.legend(handles=handles, loc='upper center', bbox_to_anchor=(0.5, -0.1),
              ncol=len(cats) + 2, frameon=False, fontsize=8, handlelength=1.4)

    summary = pd.DataFrame(counts.T, index=[pd.Timestamp(d) for d in dates], columns=cats)
    summary.insert(0, 'n', totals.astype(int)); summary.index.name = date_col
    return ax, summary


# Loading screen spliced in right after <body>: it paints before plotly.min.js and the figure load,
# and hides the raw first render until _INTERFACE_INJECT removes it (interface ready).
_LOADING_INJECT = '''
<style>
  #px-loading { position: fixed; top: 0; right: 0; bottom: 0; left: 0; z-index: 100000;
                background: white; display: flex; flex-direction: column; align-items: center;
                justify-content: center; gap: 14px; font: 13px sans-serif; color: #1D3557;
                transition: opacity .25s; }
  #px-loading.done { opacity: 0; pointer-events: none; }
  /* a CSS transform animation runs on the compositor, so it keeps turning while scripts run */
  #px-loading .px-spin { width: 44px; height: 44px; border-radius: 50%; border: 4px solid #d8dee6;
                         border-top-color: #1D3557; animation: px-spin .9s linear infinite;
                         will-change: transform; }
  @keyframes px-spin { to { transform: rotate(360deg); } }
</style>
<div id="px-loading"><div class="px-spin"></div>Loading the Px interface…</div>
'''

# JS/HTML injected by plot_3d_interface: the live interface's CSS + overlay chrome
# (filter panel, compound panel with a paginated ◀/▶ walk of a target's compounds,
# grouped volcanoes, pin/search overlay, range sliders) + a size legend docked above the
# gene legend. Spliced in before </body>; reads the injected window.__X__ globals.
_INTERFACE_INJECT = '''
<style>
  html, body { height: 100%; margin: 0; padding: 0; background: white; }
  body { display: flex; align-items: center; justify-content: center; }
  .plotly-graph-div, .js-plotly-plot {
    width: 96vw !important; height: 94vh !important; margin: 0 auto !important;
  }
  #hover-img { position: fixed; top: calc(var(--tabh) + 12px); right: 12px; z-index: 9999;
               background: white; border: 1px solid #bbb; padding: 6px;
               border-radius: 6px; box-shadow: 0 2px 8px rgba(0,0,0,0.15);
               display: none; font: 11px sans-serif; color: #333;
               max-height: calc(92vh - var(--tabh)); overflow-y: auto; max-width: 96vw;
               user-select: text; }
  #hover-img.pinned { border-color: #1D3557; border-width: 2px; padding: 5px;
                      box-shadow: 0 4px 14px rgba(0,0,0,0.25); }
  /* Tabs (2026-11-12): Explorer (the plot and its panels) and Compound (the tested-target table). The bar
     height moves the Explorer down; the Compound view covers the Explorer, which stays drawn below it. */
  :root { --tabh: 32px; }
  #ifx-tabs { position: fixed; top: 0; left: 0; right: 0; height: var(--tabh); box-sizing: border-box;
              z-index: 10003; display: flex; align-items: flex-end; gap: 4px; padding: 0 12px;
              background: #fff; border-bottom: 1px solid #cdd6e0; font: 600 12px sans-serif; }
  #ifx-tabs .tab { padding: 6px 16px; color: #1D3557; cursor: pointer; user-select: none;
                   border: 1px solid transparent; border-bottom: none; border-radius: 6px 6px 0 0; }
  #ifx-tabs .tab:hover { background: #eef2f7; }
  #ifx-tabs .tab.on { background: #fff; border-color: #cdd6e0; margin-bottom: -1px; padding-bottom: 7px; }
  #ifx-dev { align-self: center; margin-left: auto; background: #d9480f; color: white;
             font: bold 12px sans-serif; letter-spacing: 1px; padding: 2px 10px; border-radius: 4px;
             pointer-events: none; }
  #cmp-view { position: fixed; top: var(--tabh); left: 0; right: 0; bottom: 0; z-index: 10002;
              display: none; flex-direction: column; background: #fff; font: 12px sans-serif; color: #333; }
  body.tab-cmp #cmp-view { display: flex; }
  #cmp-view .cmp-bar { flex: 0 0 auto; display: flex; flex-direction: column; gap: 6px;
                       padding: 8px 12px; border-bottom: 1px solid #e3e8ef; }
  #cmp-view .cmp-line { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  #cmp-view .cmp-filters { font-size: 11px; }
  #cmp-view .cmp-filters label { cursor: pointer; white-space: nowrap; }
  #cmp-view .cmp-filters input { margin: 0 4px 0 0; vertical-align: -2px; }
  #cmp-view .cmp-flab { font-weight: 700; color: #1D3557; }
  #cmp-view .cmp-an span { color: #1D3557; cursor: pointer; font-size: 10px; }
  #cmp-view .cmp-an span:hover { text-decoration: underline; }
  #cmp-acts { display: inline-flex; gap: 10px; flex-wrap: wrap; }
  #cmp-view .cmp-pager { display: inline-flex; align-items: center; gap: 8px; margin-left: auto; }
  #cmp-view .pg-btn { cursor: pointer; user-select: none; font-size: 13px; color: #1D3557; padding: 0 8px;
                      border-radius: 4px; border: 1px solid #cdd6e0; line-height: 1.6; }
  #cmp-view .pg-btn:hover { background: #eef2f7; }
  #cmp-view .pg-btn.disabled { color: #ccc; border-color: #eee; cursor: default; background: none; }
  #cmp-page { font-size: 11px; color: #555; min-width: 110px; text-align: center; }
  #cmp-scroll { flex: 1 1 auto; overflow: auto; }
  #cmp-sw { position: relative; flex: 0 1 420px; display: flex; }
  #cmp-search { flex: 1 1 auto; min-width: 0; padding: 4px 8px; font: 12px sans-serif; border: 1px solid #bbb; border-radius: 4px; }
  #cmp-ac { position: absolute; top: 100%; left: 0; right: 0; z-index: 10001; background: #fff; border: 1px solid #bbb;
            border-top: none; border-radius: 0 0 4px 4px; max-height: 260px; overflow-y: auto; display: none;
            box-shadow: 0 3px 8px rgba(0,0,0,0.15); }
  #cmp-ac .ac-item { padding: 3px 8px; font: 12px sans-serif; cursor: pointer; }
  #cmp-ac .ac-item.active, #cmp-ac .ac-item:hover { background: #e8eef6; }
  #cmp-ac .ac-empty { padding: 3px 8px; font: 12px sans-serif; color: #999; }
  #cmp-ac .ac-tag { font-size: 9px; color: #fff; background: #b8860b; border-radius: 3px; padding: 0 4px; }
  #cmp-chips { display: none; font: 11px sans-serif; }
  #cmp-chips .pin-hd { font-weight: 700; color: #1D3557; margin-right: 4px; }
  #cmp-chips .cmp-clr { color: #888; font-weight: 400; cursor: pointer; }
  #cmp-chips .cmp-clr:hover { text-decoration: underline; }
  #cmp-chips .pin-chip { display: inline-flex; align-items: center; gap: 4px; margin: 2px 3px 0 0; padding: 1px 4px 1px 7px;
                         background: #fff7d6; border: 1px solid #FFC400; border-radius: 10px; }
  #cmp-chips .pin-cmp { background: #eef2f8; border-color: #1D3557; }
  #cmp-chips .pin-pl { background: #eaf6ef; border-color: #2a9d8f; }
  #cmp-chips .pin-n { color: #888; font-size: 10px; }
  #cmp-chips .pin-x { cursor: pointer; color: #b8860b; font-weight: 700; padding: 0 2px; }
  #cmp-chips .pin-x:hover { color: #1D3557; }
  #cmp-count { color: #555; font-size: 11px; }
  #cmp-table { border-collapse: collapse; margin: 0 12px 24px; min-width: 760px; }
  #cmp-table th { position: sticky; top: 0; z-index: 2; background: #f3f6fb; color: #1D3557; text-align: left;
                  padding: 6px 10px; border-bottom: 1px solid #cdd6e0; cursor: pointer; user-select: none;
                  white-space: nowrap; }
  #cmp-table th:hover { background: #e8eef6; }
  #cmp-table th .srt { color: #1D3557; font-size: 9px; padding-left: 4px; }
  #cmp-table td { padding: 5px 10px; border-bottom: 1px solid #eef1f5; vertical-align: middle; }
  #cmp-table td.st, #cmp-table th.st { text-align: center; }
  #cmp-table tr.cmp-row:hover td { background: #f8fafc; }
  #cmp-table tr.cmp-row.open td { background: #f3f6fb; }
  #cmp-table td.cmp-arw { width: 14px; padding-right: 0; cursor: pointer; }
  #cmp-view .fp-caret { display: inline-block; width: 10px; color: #1D3557; transition: transform .12s; }
  #cmp-table tr.cmp-row:not(.open) .fp-caret { transform: rotate(-90deg); }
  #cmp-table .st-y { color: #2b9348; font-weight: 700; font-size: 14px; }
  #cmp-table .st-n { color: #d62828; font-weight: 700; font-size: 14px; }
  #cmp-table .st-p svg { display: inline-block; vertical-align: middle; }
  #cmp-table td.cmt { max-width: 280px; font-size: 11px; color: #444; }
  #cmp-table tr.cmp-detail > td { padding: 4px 10px 12px 34px; background: #fff; }
  #cmp-view .volcano { margin-top: 6px; text-align: left; }
  #cmp-view .cmp-none { color: #999; font-style: italic; padding: 6px 2px; }
  #cmp-img { position: fixed; display: none; z-index: 5; background: #fff; border: 1px solid #cdd6e0; border-radius: 4px;
             padding: 4px; box-shadow: 0 2px 8px rgba(0,0,0,.18); pointer-events: none; }
  #cmp-img img { display: block; max-width: 320px; max-height: 240px; }
  #cmp-img .noimg { color: #999; font-style: italic; padding: 8px 12px; }
  /* The panel is fixed to the right edge and grows to the left when volcanoes open: keep the row at its own
     width on the right, so the compound cells stay under the pointer (2026-10-23). */
  #hover-img .row { display: flex; flex-direction: row; gap: 6px;
                    align-items: flex-start; flex-wrap: wrap;
                    width: fit-content; max-width: 100%; margin-left: auto; }
  #hover-img .cell { display: flex; flex-direction: column; align-items: center;
                     border: 1px solid #eee; border-radius: 4px; padding: 3px; }
  #hover-img .cell img { display: block; width: 170px; height: 110px;
                         object-fit: contain;
                         user-select: none; -webkit-user-drag: none; pointer-events: none; }
  #hover-img .cell .noimg { width: 170px; height: 110px; display: flex;
                            align-items: center; justify-content: center;
                            color: #bbb; font-style: italic; }
  #hover-img .cell .cap { padding-top: 2px; max-width: 170px; word-wrap: break-word;
                          text-align: center; line-height: 1.25;
                          user-select: text; cursor: text; }
  #hover-img .cell .cap b { user-select: all; }
  #hover-img .cell .sub { color: #777; font-size: 9px; }
  #hover-img .cell .pl  { color: #1D3557; font-size: 9px; }
  #hover-img .cell { cursor: pointer; }
  /* Click-pinned compound — its volcano(s) stay shown while you scroll. */
  #hover-img .cell.vpin { border-color: #1D3557;
                          box-shadow: 0 0 0 1px #1D3557 inset; background: #f3f6fb; }
  #hover-img .header { display: flex; align-items: center; gap: 8px;
                       padding-bottom: 4px; }
  #hover-img .gene { font-weight: 600; text-align: left; user-select: text; }
  #hover-img .meta { color: #555; font-size: 10px; font-family: ui-monospace, monospace;
                     user-select: text; flex: 1; }
  #hover-img .hint { color: #999; font-size: 10px; font-style: italic; }
  #hover-img.pinned .hint { display: none; }
  #hover-img .close { display: none; cursor: pointer; font-size: 16px;
                      color: #888; padding: 0 6px; border-radius: 3px;
                      user-select: none; line-height: 1; }
  #hover-img.pinned .close { display: inline-block; }
  #hover-img .close:hover { background: #eee; color: #333; }
  #hover-img .pager { display: none; align-items: center; justify-content: center;
                      gap: 10px; padding: 2px 0 6px 0; }
  #hover-img .pager .pg-btn { cursor: pointer; user-select: none; font-size: 15px;
                              color: #1D3557; padding: 0 8px; border-radius: 4px;
                              border: 1px solid #cdd6e0; line-height: 1.6; }
  #hover-img .pager .pg-btn:hover { background: #eef2f7; }
  #hover-img .pager .pg-btn.disabled { color: #ccc; border-color: #eee;
                                       cursor: default; background: none; }
  #hover-img .pager .pg-ind { font-size: 11px; color: #555; min-width: 150px;
                              text-align: center; }
  #hover-img .empty { color: #999; font-style: italic; padding: 6px 2px; }
  #hover-img .volcano { display: none; margin-top: 6px; text-align: center; }
  :is(#hover-img, #cmp-view) .volcano .vlabel { font-size: 10px; color: #555; margin: 4px 0 2px 0; }
  :is(#hover-img, #cmp-view) .volcano .vmiss { color: #bbb; font-style: italic; font-size: 10px; }
  :is(#hover-img, #cmp-view) .volcano img { max-width: 100%; height: auto;
                            border: 1px solid #eee; border-radius: 4px; }
  /* interactive SVG volcano (hover a significant point -> gene-name tooltip) */
  :is(#hover-img, #cmp-view) .volcano .vobj { width: 360px; height: 360px; max-width: 100%;
                              border: 1px solid #eee; border-radius: 4px; display: block;
                              margin: 0 auto; }
  /* focal-gene ring drawn client-side over the shared per-experiment base volcano */
  :is(#hover-img, #cmp-view) .volcano .vwrap { position: relative; display: inline-block; }
  :is(#hover-img, #cmp-view) .volcano .vringsvg { position: absolute; left: 0; top: 0; pointer-events: none;
                                  overflow: visible; z-index: 3; }
  :is(#hover-img, #cmp-view) .volcano .vringsvg .vpin-hit { pointer-events: all; }   /* hover a pinned gene -> its values */
  /* download icon at the top right of each volcano (saves a PNG as shown) */
  :is(#hover-img, #cmp-view) .volcano .vdl { position: absolute; top: 3px; right: 3px; z-index: 6; width: 18px; height: 18px;
                             line-height: 16px; font-size: 12px; text-align: center; cursor: pointer; color: #1D3557;
                             background: rgba(255,255,255,0.85); border: 1px solid #cdd6e0; border-radius: 3px; }
  :is(#hover-img, #cmp-view) .volcano .vdl:hover { background: #eef2f7; }
  /* volcano gene search: shown while a ligand's volcanoes are click-pinned */
  :is(#hover-img, #cmp-view) .vsearch { display: none; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 6px; }
  :is(#hover-img, #cmp-view) .vsearch.on { display: flex; }
  :is(#hover-img, #cmp-view) .vs-wrap { position: relative; display: flex; gap: 5px; flex: 0 1 360px; }
  :is(#hover-img, #cmp-view) .vs-in { flex: 1 1 auto; min-width: 0; padding: 3px 6px; font: 12px sans-serif;
                          border: 1px solid #bbb; border-radius: 4px; }
  :is(#hover-img, #cmp-view) .vs-btn { flex: 0 0 auto; padding: 3px 10px; font: 600 11px sans-serif; cursor: pointer; color: #fff;
                       background: #1D3557; border: none; border-radius: 4px; }
  :is(#hover-img, #cmp-view) .vs-btn:hover { background: #16324f; }
  :is(#hover-img, #cmp-view) .vs-ac { position: absolute; top: 100%; left: 0; right: 0; z-index: 10001; display: none;
                      background: #fff; border: 1px solid #bbb; border-top: none; border-radius: 0 0 4px 4px;
                      max-height: 220px; overflow-y: auto; box-shadow: 0 3px 8px rgba(0,0,0,0.15); text-align: left; }
  :is(#hover-img, #cmp-view) .vs-ac .ac-item { padding: 3px 8px; font: 12px sans-serif; cursor: pointer; }
  :is(#hover-img, #cmp-view) .vs-ac .ac-item.active, :is(#hover-img, #cmp-view) .vs-ac .ac-item:hover { background: #e8eef6; }
  :is(#hover-img, #cmp-view) .vs-ac .ac-empty { padding: 3px 8px; font: 12px sans-serif; color: #999; }
  :is(#hover-img, #cmp-view) .vs-chip { display: inline-flex; align-items: center; gap: 4px; margin: 0 3px 0 0;
                        padding: 1px 4px 1px 7px; font: 11px sans-serif; background: #fff;
                        border: 1px solid #1D3557; border-radius: 10px; }
  :is(#hover-img, #cmp-view) .vs-x { cursor: pointer; color: #888; font-weight: 700; padding: 0 2px; }
  :is(#hover-img, #cmp-view) .vs-x:hover, :is(#hover-img, #cmp-view) .vs-clear:hover { color: #1D3557; }
  :is(#hover-img, #cmp-view) .vs-clear { cursor: pointer; color: #888; font-size: 10px; }
  /* Grouped validation volcanoes: one stem per row, its conditions (WT/MLN/KO) side by side. */
  :is(#hover-img, #cmp-view) .volcano .vstem-lab { font-weight: 600; color: #1D3557; margin: 8px 0 2px;
                                   text-align: left; }
  :is(#hover-img, #cmp-view) .volcano .vstem { display: flex; flex-direction: row; gap: 8px;
                               align-items: flex-start; flex-wrap: nowrap; overflow-x: auto;
                               padding-bottom: 4px; position: relative; }
  :is(#hover-img, #cmp-view) .volcano .vstem .vcell { flex: 0 0 auto; text-align: center; }
  :is(#hover-img, #cmp-view) .volcano .vstem .vcell .vlabel { text-align: center; }
  :is(#hover-img, #cmp-view) .volcano .vstem .vcell.vcomp { opacity: 0.85; }
  /* broad primary-screen volcano prepended to a stem: set off by a left rule + a tinted label */
  :is(#hover-img, #cmp-view) .volcano .vstem .vcell.vprimary { border-left: 2px solid #1D6FB8; padding-left: 6px; margin-left: 2px; }
  :is(#hover-img, #cmp-view) .volcano .vstem .vcell.vprimary .vlabel { color: #1D6FB8; font-weight: 700; }
  /* overlay tracing the hovered gene's marker across a stem's WT/MLN/KO volcanoes */
  :is(#hover-img, #cmp-view) .volcano .vstem .vstem-trace { position: absolute; left: 0; top: 0;
                                            pointer-events: none; overflow: visible; z-index: 4; }
  /* invisible hover-targets over each significant-down gene point (drive the trace on hover) */
  :is(#hover-img, #cmp-view) .volcano .vstem .vhot { position: absolute; width: 14px; height: 14px;
                                     border-radius: 50%; cursor: pointer; z-index: 5; }
  :is(#hover-img, #cmp-view) .volcano .vstem .vhot:hover { box-shadow: 0 0 0 2px #1D6FB8 inset; }
  :is(#hover-img, #cmp-view) .volcano .vns { color: #b8860b; font-style: italic; }
  /* Compound tab with ubiquitinomics plots: a Proteomics and an Ubiquitinomics bar, the plots of the batch in one row */
  #cmp-view .vsec { margin: 10px 0 2px; padding: 3px 10px; background: #a7c7e7; color: #fff; font: 700 13px sans-serif;
                    letter-spacing: 0.08em; text-transform: uppercase; text-align: center; border-radius: 5px; }
  #cmp-view .volcano .ustem { display: flex; flex-direction: row; gap: 8px; align-items: flex-start; flex-wrap: nowrap;
                              overflow-x: auto; padding-bottom: 4px; }
  #cmp-view .volcano .ustem .vcell { flex: 0 0 auto; text-align: center; }
  #cmp-view .volcano .ustem .vcell .vlabel { text-align: center; font-weight: 600; color: #1D3557; }
  #cmp-view .volcano .uwrap { position: relative; display: inline-block; }
  #cmp-view .ulegend { font-size: 10px; color: #555; margin: 4px 0 2px; }
  #cmp-view .ulegend .udot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin: 0 4px 0 10px;
                             vertical-align: middle; }
  /* Pin the Plotly plot to a bounded box to the RIGHT of the filter panel and ABOVE the
     range panel, instead of letting the responsive plot fill the whole window. This makes
     the plot fit + stay centred on ANY viewport (incl. short laptop screens) — a window-
     filling plot overflowed vertically on short viewports. left clears the 415px panel;
     bottom clears the range panel. Plotly (responsive) resizes to fill this box. */
  .plotly-graph-div { position: fixed !important; left: 455px !important; right: 8px !important;
                      top: calc(var(--tabh) + 8px) !important; bottom: 205px !important;
                      width: auto !important; height: auto !important; }
  /* Plate filter — tick boxes choosing which plates' compounds + volcanoes show. */
  #filter-panel { position: fixed; top: calc(var(--tabh) + 12px); left: 12px; z-index: 9998;
                  background: white; border: 1px solid #bbb; border-radius: 6px;
                  padding: 6px 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.12);
                  font: 11px sans-serif; color: #333; max-height: calc(80vh - var(--tabh)); width: 415px;
                  overflow-y: auto; display: none; user-select: none; }
  #filter-panel .fp-group + .fp-group { margin-top: 8px; }
  /* section labels grouping the filters (Compound filters / Target filters) */
  #filter-panel .fp-section { font-weight: 700; font-size: 10px; letter-spacing: .4px;
                              text-transform: uppercase; color: #457B9D; margin: 0 0 5px; }
  #filter-panel .fp-section.fp-sec2 { margin-top: 12px; padding-top: 8px;
                                      border-top: 1px solid #ddd; }
  /* collapsible whole-section header (e.g. PIN/HIDE) */
  #filter-panel .fp-section.fp-collap { cursor: pointer; }
  #filter-panel .fp-section.collapsed .fp-caret { transform: rotate(-90deg); }
  #sec-search.collapsed + #search-group { display: none; }
  #filter-panel .pf-head { font-weight: 700; padding-bottom: 4px; cursor: pointer;
                           border-bottom: 1px solid #eee; margin-bottom: 4px; }
  #filter-panel .pf-head span { color: #1D3557; cursor: pointer; font-weight: 400;
                                font-size: 10px; }
  #filter-panel .pf-head span:hover { text-decoration: underline; }
  /* collapsible caret + collapsed state */
  #filter-panel .fp-caret { display: inline-block; width: 10px; color: #1D3557;
                            transition: transform .12s; }
  #filter-panel .fp-group.collapsed .fp-caret { transform: rotate(-90deg); }
  #filter-panel .fp-group.collapsed .fp-boxes { display: none; }
  /* plate list as two columns to keep the panel short */
  #filter-panel .fp-boxes.pf-2col { display: grid;
                                    grid-template-columns: repeat(2, max-content);
                                    column-gap: 14px; }
  #filter-panel label { display: block; padding: 1px 0; cursor: pointer; white-space: nowrap; }
  #filter-panel input { margin-right: 5px; vertical-align: middle; }
  /* Display section: 2D / 3D pill toggle */
  #filter-panel .disp-row { display: flex; align-items: center; gap: 10px; padding: 2px 0 4px; }
  #filter-panel .disp-label { font-weight: 600; color: #1D3557; }
  #filter-panel .disp-toggle, #cmp-view .disp-toggle { display: inline-flex; cursor: pointer; user-select: none;
                               border: 1px solid #bbb; border-radius: 999px; overflow: hidden;
                               font-weight: 700; font-size: 10px; }
  #filter-panel .disp-toggle .seg, #cmp-view .disp-toggle .seg { padding: 2px 11px; color: #888; background: #f0f0f0;
                                    transition: background .12s, color .12s; }
  #filter-panel .disp-toggle .seg.active, #cmp-view .disp-toggle .seg.active { color: #fff; background: #1D3557; }
  /* thin divider between the sections of the Display row and of the Compound filter line */
  #filter-panel .disp-sep, #cmp-view .disp-sep { color: #ccc; margin: 0 2px; }
  /* Labels eye toggle: click to hide/show the 'other' (non-FBXO31-dependent) gene labels */
  #filter-panel .disp-eye { display: inline-flex; align-items: center; cursor: pointer;
                            user-select: none; color: #1D3557; }
  #filter-panel .disp-eye svg { width: 18px; height: 18px; }
  #filter-panel .disp-eye .eye-shut { display: none; }
  #filter-panel .disp-eye.off { color: #b04a4a; }
  #filter-panel .disp-eye.off .eye-open { display: none; }
  #filter-panel .disp-eye.off .eye-shut { display: inline; }
  /* PNG button: saves the plot as shown (the icon of the volcano download) */
  #filter-panel .disp-dl { display: inline-flex; align-items: center; justify-content: center; width: 18px; height: 18px;
                           padding: 0; cursor: pointer; color: #1D3557; background: #fff;
                           border: 1px solid #cdd6e0; border-radius: 3px; }
  #filter-panel .disp-dl:hover { background: #eef2f7; }
  #filter-panel .disp-dl.busy { opacity: .4; cursor: wait; }
  /* Plates nested by date: collapsible sub-block per date inside the Plates group. */
  #filter-panel .pf-date + .pf-date { margin-top: 4px; }
  #filter-panel .pf-date-head { cursor: pointer; font-weight: 600; color: #1D3557;
                                padding: 2px 0; white-space: nowrap; }
  #filter-panel .pf-date-head .pf-date-n { color: #888; font-weight: 400; font-size: 10px; }
  #filter-panel .pf-date.collapsed .pf-date-boxes { display: none; }
  #filter-panel .pf-date.collapsed .fp-caret { transform: rotate(-90deg); }
  #filter-panel .pf-date-boxes { padding-left: 12px; }
  /* Validation sub-block sits at the top, separated from the dated plates by a rule. */
  #filter-panel .pf-date.pf-validation { padding-bottom: 6px; margin-bottom: 6px;
                                         border-bottom: 1px solid #c7ced9; }
  #filter-panel .pf-date.pf-validation .pf-date-head { color: #b8860b; }
  /* Validation: one checkbox per stem; ticking it toggles all its WT/MLN/KO plates. */
  #filter-panel .pf-stem-row { display: flex; align-items: center; gap: 6px; padding: 1px 0;
                               cursor: pointer; }
  #filter-panel .pf-stem-row .pf-stem-name { font-weight: 600; color: #1D3557; }
  #filter-panel .pf-stem-row .pf-stem-cond { color: #888; font-size: 10px; }
  #filter-panel .pf-stem-row input { margin-left: auto; }   /* checkbox to the right */
  /* Gene search + pin overlay */
  #gene-search-wrap { position: relative; display: flex; gap: 5px; }
  #gene-search { flex: 1 1 auto; min-width: 0; padding: 3px 6px; font: 12px sans-serif;
                 border: 1px solid #bbb; border-radius: 4px; }
  #filter-panel .mode-btn { flex: 0 0 auto; padding: 3px 10px; font: 600 11px sans-serif; cursor: pointer;
                color: #fff; background: #1D3557; border: none; border-radius: 4px; white-space: nowrap; }
  #filter-panel .mode-btn:hover { background: #16324f; }
  #select-btn.active { background: #ff8c00; }            /* pin mode = orange */
  #select-btn.active:hover { background: #e67e00; }
  #hide-btn.active { background: #d62828; }              /* hide mode = red */
  #hide-btn.active:hover { background: #b81f1f; }
  #gene-ac { position: absolute; top: 100%; left: 0; right: 0; z-index: 10001;
             background: #fff; border: 1px solid #bbb; border-top: none; border-radius: 0 0 4px 4px;
             max-height: 220px; overflow-y: auto; display: none; box-shadow: 0 3px 8px rgba(0,0,0,0.15); }
  #gene-ac .ac-item { padding: 3px 8px; font: 12px sans-serif; cursor: pointer; }
  #gene-ac .ac-item.active, #gene-ac .ac-item:hover { background: #e8eef6; }
  #gene-ac .ac-empty { padding: 3px 8px; font: 12px sans-serif; color: #999; }
  #gene-ac .ac-tag { font-size: 9px; color: #fff; background: #b8860b; border-radius: 3px; padding: 0 4px; }
  /* click-to-select mode: target (crosshair) cursor over the plot + compound rows */
  body.select-mode .plotly-graph-div, body.select-mode .plotly-graph-div canvas { cursor: crosshair !important; }
  body.select-mode #ifx-row .cell { cursor: crosshair !important; }
  #pinned-box { margin-top: 6px; display: none; }
  #pinned-box .pin-hd { font-weight: 700; font-size: 11px; color: #1D3557; padding-bottom: 3px; }
  #pinned-box #pin-clear { color: #888; font-weight: 400; cursor: pointer; }
  #pinned-box #pin-clear:hover { text-decoration: underline; }
  #pinned-box .pin-chip { display: inline-flex; align-items: center; gap: 4px; margin: 2px 3px 0 0;
                          padding: 1px 4px 1px 7px; font: 11px sans-serif; background: #fff7d6;
                          border: 1px solid #FFC400; border-radius: 10px; }
  #pinned-box .pin-x { cursor: pointer; color: #b8860b; font-weight: 700; padding: 0 2px; }
  #pinned-box .pin-x:hover { color: #1D3557; }
  #pinned-box .pin-cmp { background: #eef2f8; border-color: #1D3557; }
  #pinned-box .pin-n { color: #888; font-size: 10px; }
  /* Master "show pinned genes" toggle — positioned by JS just below the Plotly legend */
  #pin-toggle { position: fixed; display: none; z-index: 9998; padding: 3px 8px;
                background: rgba(255,255,255,0.92); border: 1px solid #FFC400;
                border-radius: 10px; font: 11px sans-serif; color: #1D3557;
                box-shadow: 0 1px 3px rgba(0,0,0,0.12); user-select: none; }
  #pin-toggle label { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; }
  #pin-toggle input { cursor: pointer; margin: 0; }
  #pin-toggle #pin-toggle-n { color: #888; }
  #pin-toggle #pin-toggle-solo { color: #b8860b; font-weight: 700; }
  #pin-toggle.solo { background: #FFF3C4; border-color: #b8860b; }
  /* HIDE sub-block (mirror of pin, in red) */
  #hide-search-wrap { position: relative; display: flex; gap: 5px; margin-top: 8px; }
  #hide-search { flex: 1 1 auto; min-width: 0; padding: 3px 6px; font: 12px sans-serif;
                 border: 1px solid #bbb; border-radius: 4px; }
  #hide-ac { position: absolute; top: 100%; left: 0; right: 0; z-index: 10001;
             background: #fff; border: 1px solid #bbb; border-top: none; border-radius: 0 0 4px 4px;
             max-height: 220px; overflow-y: auto; display: none; box-shadow: 0 3px 8px rgba(0,0,0,0.15); }
  #hide-ac .ac-item { padding: 3px 8px; font: 12px sans-serif; cursor: pointer; }
  #hide-ac .ac-item.active, #hide-ac .ac-item:hover { background: #fdecec; }
  #hide-ac .ac-empty { padding: 3px 8px; font: 12px sans-serif; color: #999; }
  #hide-ac .ac-tag { font-size: 9px; color: #fff; background: #b8860b; border-radius: 3px; padding: 0 4px; }
  /* click-to-hide mode: a 'no' (not-allowed) cursor over the plot + compound rows */
  body.hide-mode .plotly-graph-div, body.hide-mode .plotly-graph-div canvas { cursor: not-allowed !important; }
  body.hide-mode #ifx-row .cell { cursor: not-allowed !important; }
  #hidden-box { margin-top: 6px; display: none; }
  #hidden-box .pin-hd { font-weight: 700; font-size: 11px; color: #d62828; padding-bottom: 3px; }
  #hidden-box #hide-clear { color: #888; font-weight: 400; cursor: pointer; }
  #hidden-box #hide-clear:hover { text-decoration: underline; }
  #hidden-box .hide-chip { display: inline-flex; align-items: center; gap: 4px; margin: 2px 3px 0 0;
                           padding: 1px 4px 1px 7px; font: 11px sans-serif; background: #fdecec;
                           border: 1px solid #d62828; border-radius: 10px; }
  #hidden-box .pin-x { cursor: pointer; color: #d62828; font-weight: 700; padding: 0 2px; }
  #hidden-box .pin-x:hover { color: #1D3557; }
  #hidden-box .pin-n { color: #888; font-size: 10px; }
  /* Download selection */
  #sec-download { display: flex; align-items: center; justify-content: space-between; }
  #dl-btn { padding: 2px 10px; font: 600 11px sans-serif; cursor: pointer; text-transform: none;
            letter-spacing: 0; color: #fff; background: #1D3557; border: none; border-radius: 4px; }
  #dl-btn:hover { background: #16324f; }
  #dl-note { margin-top: 5px; font: 11px sans-serif; color: #2A9D8F; word-break: break-all; }
  /* Session save/load: two buttons in the section header (mirror #dl-btn) */
  #sec-session { display: flex; align-items: center; justify-content: space-between; }
  #sec-session .sess-btns { display: inline-flex; gap: 6px; }
  #sess-save-btn, #sess-load-btn { padding: 2px 10px; font: 600 11px sans-serif; cursor: pointer;
            text-transform: none; letter-spacing: 0; color: #fff; background: #1D3557; border: none; border-radius: 4px; }
  #sess-save-btn:hover, #sess-load-btn:hover { background: #16324f; }
  #sess-note { margin-top: 5px; font: 11px sans-serif; color: #2A9D8F; word-break: break-all; }
  #size-legend {           /* docked just above the top-right gene legend (positioned in JS) */
    position: fixed; top: calc(var(--tabh) + 64px); right: 18px; z-index: 9998;
    background: white; border: 1px solid #bbb; padding: 6px 8px;
    border-radius: 6px; box-shadow: 0 2px 8px rgba(0,0,0,0.12);
    font: 11px sans-serif; color: #333; user-select: none;
  }
  #size-legend .szl-title { font-weight: 600; color: #555; padding-bottom: 4px; }
  #size-legend .szl-row { display: flex; align-items: flex-end; gap: 7px; }
  #size-legend .szl-item { display: flex; flex-direction: column; align-items: center; gap: 2px; }
  #size-legend .szl-dot { border-radius: 50%; background: #cfd8dc; border: 1.5px solid #607d8b; }
  #size-legend .szl-n { font-size: 9px; color: #666; line-height: 1; }
  /* the modebar sits above the size key (positionModebar): its button tips open upward, else the key hides them */
  .js-plotly-plot .plotly .modebar [data-title]:before, .js-plotly-plot .plotly .modebar [data-title]:after { top: auto; bottom: 110%; }
  .js-plotly-plot .plotly .modebar [data-title]:before { margin-top: 0; margin-bottom: -12px;
                                                         border-bottom-color: transparent; border-top-color: #69738a; }
  .js-plotly-plot .plotly .modebar-btn.busy { opacity: .4; cursor: wait; }
  /* Per-gene degradation-research box (bottom-right). */
  #research-box { position: fixed; right: 12px; bottom: 12px; z-index: 9998;
                  background: white; border: 1px solid #bbb; border-radius: 6px;
                  padding: 8px 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.15);
                  font: 11px sans-serif; color: #333; width: 360px; max-height: 52vh;
                  overflow-y: auto; display: none; user-select: text; }
  #research-box.pinned { border-color: #1D3557; border-width: 2px; }
  #research-box .rb-head { display: flex; align-items: baseline; gap: 8px;
                           padding-bottom: 4px; border-bottom: 1px solid #eee;
                           margin-bottom: 6px; flex-wrap: wrap; }
  #research-box .rb-gene { font-weight: 700; font-size: 13px; }
  #research-box .rb-class { color: #666; font-size: 10px; }
  #research-box .rb-conf { font-size: 9px; font-weight: 700; padding: 1px 6px;
                           border-radius: 8px; color: #fff; }
  #research-box .rb-sec { margin-bottom: 5px; line-height: 1.3; }
  #research-box .rb-lab { font-weight: 600; color: #1D3557; }
  #research-box .rb-src a { color: #1D3557; text-decoration: none; margin-right: 6px;
                            font-size: 10px; }
  #research-box .rb-src a:hover { text-decoration: underline; }
  /* Range sliders — flattened: 3 axes side-by-side, bottom-left. */
  #range-panel { position: fixed; bottom: 12px; left: 12px; z-index: 9998;
                 background: white; border: 1px solid #bbb; border-radius: 6px;
                 padding: 6px 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.12);
                 font: 11px sans-serif; color: #333;
                 display: none; user-select: none; }
  #range-panel .rp-title { font-weight: 700; padding-bottom: 4px;
                           border-bottom: 1px solid #eee; margin-bottom: 6px; }
  #range-panel .rp-count { color: #1D3557; font-weight: 400; font-size: 10px; }
  #range-panel .rp-cols { display: flex; gap: 16px; align-items: flex-start; }
  #range-panel .rp-row { margin: 0; width: 165px; }
  /* fixed-height header (name + value each on its own line) so the three dual
     sliders line up regardless of label length */
  #range-panel .rp-name { display: block; font-weight: 600; line-height: 13px;
                          min-height: 26px; }
  #range-panel .rp-val  { display: block; float: none; color: #555;
                          font-family: ui-monospace, monospace; font-size: 10px;
                          margin: 1px 0 3px 0; }
  /* the lo/hi numbers are edited in place — click and type to set the range */
  #range-panel .rp-edit { cursor: text; padding: 0 2px; border-radius: 2px;
                          border-bottom: 1px dotted #aab; outline: none; }
  #range-panel .rp-edit:hover  { background: #eef1f6; }
  #range-panel .rp-edit:focus  { background: #fff; color: #1D3557;
                                 border-bottom: 1px solid #1D3557; }
  /* one dual-handle slider per axis: two range inputs overlaid on one track */
  #range-panel .rp-dual { position: relative; height: 20px; margin-top: 7px; }
  #range-panel .rp-dual .rp-track { position: absolute; top: 8px; left: 0; right: 0;
                                    height: 4px; background: #d8dee6; border-radius: 2px; }
  #range-panel .rp-dual input[type=range] { position: absolute; top: 0; left: 0;
      width: 100%; height: 20px; margin: 0; background: none; pointer-events: none;
      -webkit-appearance: none; appearance: none; }
  #range-panel .rp-dual input[type=range]::-webkit-slider-thumb {
      -webkit-appearance: none; appearance: none; pointer-events: all;
      height: 16px; width: 16px; border-radius: 50%; background: #1D3557;
      border: 2px solid #fff; box-shadow: 0 1px 3px rgba(0,0,0,0.3); cursor: pointer; }
  #range-panel .rp-dual input[type=range]::-moz-range-thumb { pointer-events: all;
      height: 16px; width: 16px; border-radius: 50%; background: #1D3557;
      border: 2px solid #fff; cursor: pointer; }
  #range-panel .rp-dual input[type=range]::-webkit-slider-runnable-track { background: none; }
  #range-panel .rp-dual input[type=range]::-moz-range-track { background: none; }
  #range-panel .rp-reset { color: #1D3557; cursor: pointer; font-size: 10px;
                           font-weight: 400; }
  #range-panel .rp-reset:hover { text-decoration: underline; }
</style>
<div id="ifx-tabs">
  <div class="tab on" data-tab="explorer">Explorer</div>
  <div class="tab" data-tab="compound" title="One row per Molecule-Batch ID and gene: the significant hits and the tested targets">Compound</div>
</div>
<div id="cmp-view">
  <div class="cmp-bar">
    <div class="cmp-line">
      <span id="cmp-sw"><input type="search" id="cmp-search" placeholder="search, or pin a batch, compound, gene, plate or date…" autocomplete="off" spellcheck="false"
             title="Type to filter the rows. Push Enter (or click a suggestion) to pin a Molecule-Batch ID, a compound, a gene, a plate or a date (its plates). Paste a list to pin every name that matches. A row shows when it matches any pinned name."><div id="cmp-ac"></div></span>
      <span id="cmp-count"></span>
      <span class="cmp-pager"><span class="pg-btn" id="cmp-prev" title="previous page">◀</span><span id="cmp-page"></span><span class="pg-btn" id="cmp-next" title="next page">▶</span></span>
    </div>
    <div id="cmp-chips"></div>
    <div class="cmp-line cmp-filters">
      <span class="cmp-flab">Plates</span>
      <label title="the rows whose gene went down significantly in a primary-screen experiment of the batch; an open row shows the primary-screen volcanoes"><input type="checkbox" id="cmp-prim" checked>primary</label>
      <label title="the rows with a tick in a validation column (every status column but Primary: a YES in the validation report), and the '-' rows with a validation-plate experiment; an open row shows the validation and the primary-screen volcanoes"><input type="checkbox" id="cmp-val" checked>validation</label>
      <label title="only the rows whose gene went down significantly on a plate that the Explorer Plates filter ticks (a link with Plate= ticks this box); an open row shows only the volcanoes of these plates"><input type="checkbox" id="cmp-pl">Explorer plates<span id="cmp-pln"></span></label>
      <span class="disp-sep cmp-dv">|</span>
      <span class="cmp-flab cmp-dv">Compounds</span>
      <label class="cmp-dv" title="the compounds of the devalidated list (the Explorer Validation filter); untick to hide their rows"><input type="checkbox" id="cmp-dv" checked>devalidated</label>
      <span class="disp-sep">|</span>
      <span class="cmp-flab" title="the number of genes that an experiment significantly down-modulated, in buckets; a row shows when one of its hits (or tested-target experiments) on a ticked plate kind has a ticked level; Silent: the '-' rows, the batches with no hit">Activity</span>
      <span class="cmp-an"><span data-a="all">all</span> / <span data-a="none">none</span></span>
      <span id="cmp-acts"></span>
      <span class="disp-sep cmp-hot">|</span>
      <span class="cmp-flab cmp-hot">Targets</span>
      <span class="disp-toggle cmp-hot" id="cmp-hot" role="switch" aria-checked="false" title="all: every gene; &#x1F525;: only the hot targets (config HOT_TARGETS) and their compounds"><span class="seg active" data-hot="0">all</span><span class="seg" data-hot="1">&#x1F525;</span></span>
    </div>
  </div>
  <div id="cmp-scroll"><table id="cmp-table"><thead></thead><tbody></tbody></table></div>
  <div id="cmp-img"></div>
</div>
<div id="filter-panel">
  <div class="fp-section fp-collap" id="sec-search"><span class="fp-caret">&#9662;</span>PIN/HIDE</div>
  <div class="fp-group" id="search-group">
    <div id="gene-search-wrap">
      <input type="text" id="gene-search" placeholder="search or paste a list to pin…" autocomplete="off" spellcheck="false"
             title="Type a gene or a compound to pin it, or paste a list of names (commas, spaces or new lines between them) to pin every name that matches">
      <button id="select-btn" class="mode-btn" title="Pin mode — when on (orange), click a target dot or a compound row to pin it">Pin</button>
      <div id="gene-ac"></div>
    </div>
    <div id="pinned-box"></div>
    <div id="hide-search-wrap">
      <input type="text" id="hide-search" placeholder="search to hide…" autocomplete="off" spellcheck="false">
      <button id="hide-btn" class="mode-btn" title="Hide mode — when on (red), click a target dot or a compound row to hide it">Hide</button>
      <div id="hide-ac"></div>
    </div>
    <div id="hidden-box"></div>
  </div>
  <div class="fp-section fp-sec2" id="sec-display">Display</div>
  <div class="fp-group" id="display-group">
    <div class="disp-row">
      <span class="disp-label">Axes</span>
      <span class="disp-toggle" id="disp-toggle" role="switch" title="3D = SAR predictability × association × MS score; 2D = a flat association × MS view (SAR axis hidden; SAR range slider still filters).">
        <span class="seg seg2d active" data-mode="2D">2D</span><span class="seg seg3d" data-mode="3D">3D</span>
      </span>
      <span class="disp-sep">|</span>
      <span class="disp-label">Color</span>
      <span class="disp-toggle" id="color-toggle" role="switch" title="V = colour genes by FBXO31 validation (purple = dependent, orange = independent, light blue = other); D = colour by disease area. The top-right legend follows the mode.">
        <span class="seg segV active" data-cmode="V">V</span><span class="seg segD" data-cmode="D">D</span>
      </span>
      <span class="disp-sep">|</span>
      <span class="disp-label">Labels</span>
      <span class="disp-eye" id="label-toggle" role="switch" tabindex="0" title="Show or hide the gene-name labels of 'other' (non-FBXO31-dependent) genes on the plot. FBXO31-dependent labels always stay. Pinned genes always keep their labels.">
        <svg class="eye-open" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>
        <svg class="eye-shut" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>
      </span>
      <span class="disp-sep">|</span>
      <button type="button" class="disp-dl" id="plot-dl" title="Save the plot as a PNG image: the view as shown, with the gene legend and the size key"><svg viewBox="0 0 16 16" width="12" height="12"><path d="M8 2v8M4.5 6.5 8 10l3.5-3.5M3 13.5h10" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
    </div>
  </div>
  <div class="fp-section fp-sec2" id="sec-compound">Compound filters</div>
  <div class="fp-group collapsed" id="plate-group">
    <div class="pf-head" title="Show only experiments run on the ticked assay plates; a gene greys out when none of its compounds were measured on a ticked plate."><span class="fp-caret">&#9662;</span>Plates <span id="pf-all">all</span> / <span id="pf-none">none</span></div>
    <div id="pf-boxes" class="fp-boxes pf-2col"></div>
  </div>
  <div class="fp-group collapsed" id="activity-group">
    <div class="pf-head" title="Keep only compound experiments at the ticked activity levels — the bucketed number of genes that compound significantly down-modulated."><span class="fp-caret">&#9662;</span>Activity <span id="af-all">all</span> / <span id="af-none">none</span></div>
    <div id="af-boxes" class="fp-boxes"></div>
  </div>
  <div class="fp-group collapsed" id="compound-group" style="display:none">
    <div class="pf-head" title="Toggle whole compound classes on or off — control compounds and known contaminants."><span class="fp-caret">&#9662;</span>Other</div>
    <div id="cf-boxes" class="fp-boxes"><label><input type="checkbox" id="control-toggle" checked> Controls</label><label><input type="checkbox" id="contaminant-toggle" checked> Contaminants</label></div>
  </div>
  <div class="fp-group collapsed" id="validation-compound-group" style="display:none">
    <div class="pf-head" title="Show or hide compounds by FBXO31 validation status — validated (dependent) vs devalidated (independent) compounds."><span class="fp-caret">&#9662;</span>Validation <span id="vcf-all">all</span> / <span id="vcf-none">none</span></div>
    <div id="vcf-boxes" class="fp-boxes"></div>
  </div>
  <div class="fp-section fp-sec2" id="sec-target">Target filters</div>
  <div class="fp-group collapsed" id="depmap-group" style="display:none">
    <div class="pf-head" title="Filter genes by their DepMap cell-fitness class (Pan-essential, Selective, Non-essential)."><span class="fp-caret">&#9662;</span>DepMap dependency <span id="df-all">all</span> / <span id="df-none">none</span></div>
    <div id="df-boxes" class="fp-boxes"></div>
  </div>
  <div class="fp-group collapsed" id="confidence-group" style="display:none">
    <div class="pf-head" title="Filter genes by the confidence of the degradation-target research assessment (High, Med, Low)."><span class="fp-caret">&#9662;</span>Confidence <span id="cn-all">all</span> / <span id="cn-none">none</span></div>
    <div id="cn-boxes" class="fp-boxes"></div>
  </div>
  <div class="fp-group collapsed" id="lof-group" style="display:none">
    <div class="pf-head" title="Filter genes by whether loss of function is expected to be therapeutically beneficial (Yes, No, Maybe)."><span class="fp-caret">&#9662;</span>LoF benefit <span id="lf-all">all</span> / <span id="lf-none">none</span></div>
    <div id="lf-boxes" class="fp-boxes"></div>
  </div>
  <div class="fp-group collapsed" id="validation-group" style="display:none">
    <div class="pf-head" title="Filter genes by FBXO31 validation status — experimentally dependent vs independent targets."><span class="fp-caret">&#9662;</span>Validation <span id="vf-all">all</span> / <span id="vf-none">none</span></div>
    <div id="vf-boxes" class="fp-boxes"></div>
  </div>
  <div class="fp-section fp-sec2" id="sec-download">Download selection<button id="dl-btn" title="Download the current selection (proteins + their compounds) as CSV">Save</button></div>
  <div class="fp-group" id="download-group">
    <div id="dl-note"></div>
  </div>
  <div class="fp-section fp-sec2" id="sec-session">Session<span class="sess-btns"><button id="sess-save-btn" title="Save the whole interface state (pins, hides, filters, ranges, view) to a .iface file">Save</button><button id="sess-load-btn" title="Load a previously saved .iface session and restore its state">Load</button><button id="sess-link-btn" title="Copy a shareable link (URL hash) that reproduces the current plates + pinned/hidden genes & compounds">Link</button></span></div>
  <div class="fp-group" id="session-group">
    <input type="file" id="sess-file" accept=".iface,.json,application/json" style="display:none">
    <div id="sess-note"></div>
  </div>
</div>
<div id="hover-img">
  <div class="header">
    <span class="gene" id="ifx-gene"></span>
    <span class="meta" id="ifx-meta"></span>
    <span class="hint">hover → click dot to pin → ◀ ▶ to page → hover a compound to peek, click it to pin its volcano(s) · tick plates at left</span>
    <span class="close" id="ifx-close" title="Close (Esc)">×</span>
  </div>
  <div class="pager" id="ifx-pager">
    <span class="pg-btn" id="ifx-prev" title="previous (←)">◀</span>
    <span class="pg-ind" id="ifx-ind"></span>
    <span class="pg-btn" id="ifx-next" title="next (→)">▶</span>
  </div>
  <div class="row" id="ifx-row"></div>
  <div class="vsearch" id="ifx-vsearch">
    <div class="vs-wrap">
      <input type="text" id="ifx-vs-in" class="vs-in" placeholder="search a gene to show in the volcanoes…" autocomplete="off" spellcheck="false">
      <button class="vs-btn" id="ifx-vs-btn" title="Show this gene in every volcano, like a hit">Pin</button>
      <div class="vs-ac" id="ifx-vs-ac"></div>
    </div>
    <span class="vs-chips" id="ifx-vs-chips"></span>
  </div>
  <div class="volcano" id="ifx-volcano"></div>
</div>
<div id="size-legend"></div>
<div id="pin-toggle" title="Show or hide pinned genes (double-click to show ONLY pinned genes)">
  <label><input type="checkbox" id="pin-toggle-cb" checked> ★ pinned <span id="pin-toggle-n">0</span><span id="pin-toggle-solo"></span></label>
</div>
<div id="research-box"></div>
<div id="range-panel">
  <div class="rp-title">Ranges <span class="rp-reset" id="rp-reset">reset</span>
    <span class="rp-count" id="rp-count"></span></div>
  <div class="rp-cols">
    <div class="rp-row" data-axis="x">
      <span class="rp-name" id="x-name"></span><span class="rp-val" id="x-val"></span>
      <div class="rp-dual"><div class="rp-track"></div>
        <input type="range" id="x-lo"><input type="range" id="x-hi"></div>
    </div>
    <div class="rp-row" data-axis="y">
      <span class="rp-name" id="y-name"></span><span class="rp-val" id="y-val"></span>
      <div class="rp-dual"><div class="rp-track"></div>
        <input type="range" id="y-lo"><input type="range" id="y-hi"></div>
    </div>
    <div class="rp-row" data-axis="z">
      <span class="rp-name" id="z-name"></span><span class="rp-val" id="z-val"></span>
      <div class="rp-dual"><div class="rp-track"></div>
        <input type="range" id="z-lo"><input type="range" id="z-hi"></div>
    </div>
  </div>
</div>
<script>
  document.addEventListener("DOMContentLoaded", function() {
    var TABH  = (document.getElementById("ifx-tabs") || {}).offsetHeight || 0;   // the tab bar moves the Explorer down
    var box   = document.getElementById("hover-img");
    var row   = document.getElementById("ifx-row");
    var gn    = document.getElementById("ifx-gene");
    var meta  = document.getElementById("ifx-meta");
    var clo   = document.getElementById("ifx-close");
    var pager = document.getElementById("ifx-pager");
    var prevB = document.getElementById("ifx-prev");
    var nextB = document.getElementById("ifx-next");
    var indEl = document.getElementById("ifx-ind");
    var volBox = document.getElementById("ifx-volcano");
    var researchBox = document.getElementById("research-box");
    var research = window.__GENE_RESEARCH__ || {};
    var sizeEl = document.getElementById("size-legend");
    var pf     = document.getElementById("filter-panel");
    var pfBoxes = document.getElementById("pf-boxes");
    var afBoxes = document.getElementById("af-boxes");
    var dfBoxes = document.getElementById("df-boxes");
    var cnBoxes = document.getElementById("cn-boxes");
    var lfBoxes = document.getElementById("lf-boxes");
    var vfBoxes = document.getElementById("vf-boxes");
    var vcfBoxes = document.getElementById("vcf-boxes");
    var pageSize = window.__PAGE_SIZE__ || 5;
    var plates = window.__PLATES__ || [];
    var ticked = {};
    var plateDefaults = window.__PLATE_DEFAULTS__ || null;   // plates to start ticked; null/absent = all
    // Validation plates — names ending in a configured suffix (e.g. WT / MLN / KO) — get a
    // dedicated "validation" sub-block in the Plates filter and start unticked unless plate_defaults lists them.
    var _valSuffixes = window.__VALIDATION_SUFFIXES__ || [];
    var _valRe = _valSuffixes.length ? new RegExp('(' + _valSuffixes.join('|') + ')$', 'i') : null;
    function isValidationPlate(p) { return !!_valRe && _valRe.test(p); }
    // pl[10] flags a broad primary-screen volcano attached to a validation stem (rendered as the
    // stem's leading cell); it rides along whenever the stem is shown, ignoring its own plate tick.
    function isPrimaryPlate(pl) { return pl[10] === 1; }
    var _valSufRank = {};
    _valSuffixes.forEach(function(s, i) { _valSufRank[s.toUpperCase()] = i; });
    function valSufOf(p)  { var m = _valRe && p.match(_valRe); return m ? m[1].toUpperCase() : ""; }
    function valStemOf(p) { return _valRe ? p.replace(_valRe, "") : p; }
    function valRank(p)   { var r = _valSufRank[valSufOf(p)]; return r === undefined ? 99 : r; }
    // Group a list of validation plates by stem; stems in plate-number order (Pw10 before Pw107), member plates WT, MLN, KO.
    function validationGroups(list) {
      var groups = {}, gorder = [];
      list.forEach(function(p) {
        var st = valStemOf(p);
        if (!groups[st]) { groups[st] = []; gorder.push(st); }
        groups[st].push(p);
      });
      gorder.sort(function(a, b) { return a.localeCompare(b, undefined, {numeric: true}); });
      return gorder.map(function(st) {
        return {stem: st, plates: groups[st].sort(function(a, b) { return valRank(a) - valRank(b); })};
      });
    }
    // a listed plate starts ticked (SHOW_PLATE 'validation <date>' lists validation plates); no list -> all but validation
    plates.forEach(function(p) {
      ticked[p] = plateDefaults ? plateDefaults.indexOf(p) !== -1 : !isValidationPlate(p);
    });
    var activities = window.__ACTIVITIES__ || [];
    // Optional focus set: if __ACTIVITY_DEFAULTS__ is given, only those levels
    // start ticked (others off) so the view opens focused on e.g. Low + Single.
    var actDefaults = window.__ACTIVITY_DEFAULTS__ || null;
    var tickedAct = {};
    activities.forEach(function(a) {
      tickedAct[a] = actDefaults ? (actDefaults.indexOf(a) !== -1) : true;
    });
    // Current MS-score (z) slider window, set by applyRanges. The MS slider filters each compound
    // experiment by its OWN MS score (plate-row index 8), NOT the gene's plotted z (which stays fixed so
    // dots keep their position); see geneHasVisibleCompound. A validation target's own validation
    // experiments carry its validation score (2026-10-26).
    var msLo = -Infinity, msHi = Infinity;
    // Control-compound filter: a single tickbox in the Activity panel. When OFF,
    // every entry whose compound id is a control is hidden everywhere — panel list,
    // volcanoes, and gene greying — exactly like an activity level being unticked.
    var controlCompounds = {};
    (window.__CONTROL_COMPOUNDS__ || []).forEach(function(c) { controlCompounds[c] = true; });
    var controlOn = (window.__CONTROL_DEFAULT_ON__ !== false);  // default state of the tickbox
    var contaminantCompounds = {};
    (window.__CONTAMINANT_COMPOUNDS__ || []).forEach(function(c) { contaminantCompounds[c] = true; });
    var contaminantOn = (window.__CONTAMINANT_DEFAULT_ON__ !== false);
    // A compound is shown unless its class is toggled off (controls and/or contaminants).
    function cmpAllowed(t) {
      if (isHiddenCompound(t[0])) return false;   // hidden compounds drop from count/export/panel
      if (!cmpValAllowed(t[0])) return false;     // compound-validation (FBXO31 dependent/independent)
      if (!controlOn && controlCompounds[t[0]]) return false;
      if (!contaminantOn && contaminantCompounds[t[0]]) return false;
      return true;
    }
    // DepMap dependency filter (gene-level): each gene's depmap_dependency category
    // (Pan-essential / Selective / Non-essential / Other / "(no data)"). Unticking a
    // category greys out the genes in it. Reuses the generic checkbox group below.
    var geneDepmap = window.__GENE_DEPMAP__ || {};
    var depmapCats = window.__DEPMAP_CATS__ || [];
    // Optional focus default: if __*_DEFAULTS__ is a list, only those categories start
    // ticked (an empty list ticks none); null/absent => all ticked. [] is truthy in JS,
    // so "|| null" preserves an emitted empty list while mapping a missing global to null.
    var depDefaults = window.__DEPMAP_DEFAULTS__ || null;
    var tickedDep = {};
    depmapCats.forEach(function(c) { tickedDep[c] = depDefaults ? (depDefaults.indexOf(c) !== -1) : true; });
    function depAllowed(gene) {
      if (!depmapCats.length) return true;
      return tickedDep[geneDepmap[gene] || "(no data)"] !== false;
    }
    // Research confidence filter (gene-level): High / Med / Low / "(no data)".
    var geneConf = window.__GENE_CONF__ || {};
    var confCats = window.__CONF_CATS__ || [];
    var confDefaults = window.__CONF_DEFAULTS__ || null;
    var tickedConf = {};
    confCats.forEach(function(c) { tickedConf[c] = confDefaults ? (confDefaults.indexOf(c) !== -1) : true; });
    function confAllowed(gene) {
      if (!confCats.length) return true;
      return tickedConf[geneConf[gene] || "(no data)"] !== false;
    }
    // LoF therapeutic benefit filter (gene-level): Yes / No / Maybe / "(no data)".
    var geneLof = window.__GENE_LOF__ || {};
    var lofCats = window.__LOF_CATS__ || [];
    var lofDefaults = window.__LOF_DEFAULTS__ || null;
    var tickedLof = {};
    lofCats.forEach(function(c) { tickedLof[c] = lofDefaults ? (lofDefaults.indexOf(c) !== -1) : true; });
    function lofAllowed(gene) {
      if (!lofCats.length) return true;
      return tickedLof[geneLof[gene] || "(no data)"] !== false;
    }
    // Target-validation filter (gene-level): "Yes" tickbox controls genes in
    // validated_targets, "No" controls devalidated_targets. A gene in neither
    // set is unaffected; a gene in both shows while either box is ticked.
    var validatedSet = {};
    (window.__VALIDATED_TARGETS__ || []).forEach(function(g) { validatedSet[g] = true; });
    var devalidatedSet = {};
    (window.__DEVALIDATED_TARGETS__ || []).forEach(function(g) { devalidatedSet[g] = true; });
    // Colour mode: "V" = colour genes by FBXO31 validation (purple dependent / orange
    // independent / light-blue rest), "D" = by disease area (the per-trace colours). The
    // V/D pill toggles it; recolor3d (applyRanges) re-applies whichever mode is active.
    var VCOL = window.__VALIDATION_COLORS__ || {dependent: {fill: "#B98BD6", ring: "#7B2D8E"},
                                                independent: {fill: "#F2B366", ring: "#D07C1A"},
                                                rest: {fill: "#B3D4E6", ring: "#6BA3C7"},
                                                background: "#CFE3F0"};
    var VAL_LEGEND_TRACES = window.__VAL_LEGEND_TRACES__ || [];   // legend-proxy traces carrying the V-mode keys
    var COLOR_MODE = (window.__COLOR_MODE_DEFAULT__ === "D") ? "D" : "V";
    // Static marker size: px keyed by how many compounds a gene is significant in (grand
    // total, filter-independent). applyRanges/buildPinTrace paint it via sizeOf on every render.
    var SIZE_BUCKETS = window.__SIZE_BUCKETS__ || [6, 8, 10, 12, 15, 20];
    var GENE_SIZE = window.__GENE_SIZE__ || {};
    function sizeOf(g) { return GENE_SIZE[g] || SIZE_BUCKETS[0]; }
    // Thick rings: gl3d caps marker.line.width, so the ring is a LARGER dot (fill + 2*RING_PX)
    // in the ring colour, drawn in a dedicated underlay trace under the fills (see applyRanges/buildPinTrace).
    var RING_PX = window.__RING_PX__ || 4;
    var AREA_RING_TRACE = window.__AREA_RING_TRACE__;   // undefined-safe; guarded before use
    var PIN_RING_TRACE = window.__PIN_RING_TRACE__;
    var CLICK_RING = "#2ca02c";   // ring colour marking the currently clicked (panel-pinned) gene
    // FBXO31 category → dark ring + light fill (like the reference volcano circles).
    function valCatOf(g) { return validatedSet[g] ? "dependent" : (devalidatedSet[g] ? "independent" : "rest"); }
    var hideOtherLabels = (window.__LABELS_DEFAULT_ON__ === false);   // Labels eye toggle: true -> only FBXO31-dependent (+ pinned) genes keep labels
    var setLabelsHook = function() {};   // set in the Labels block; puts the eye on (true) / off (false) for a session or link
    var setOtherHook = function() {};    // set in the range block; shows (true) / hides (false) the V-mode "other" genes for a link
    function valFillOf(g) { return (VCOL[valCatOf(g)] || {}).fill || "#cccccc"; }
    function valRingOf(g) { return (VCOL[valCatOf(g)] || {}).ring || "#333333"; }
    var VAL_CATS = ["dependent", "independent", "rest"];   // same order as VAL_LEGEND_TRACES
    var valCatShown = {dependent: true, independent: true, rest: true};   // V-mode legend category filter
    var valLabelYes = window.__VAL_LABEL_YES__ || "Yes";   // label for the validated box
    var valLabelNo  = window.__VAL_LABEL_NO__  || "No";    // label for the devalidated box
    var valCats = window.__VALIDATION_CATS__ || [];        // subset of the two labels present
    var valDefaults = window.__VALIDATION_DEFAULTS__ || null;
    var tickedVal = {};
    valCats.forEach(function(c) { tickedVal[c] = valDefaults ? (valDefaults.indexOf(c) !== -1) : true; });
    // V-mode legend keys follow the Target-validation tickboxes: unticking a category's box removes
    // its legend key (dependent<->valLabelYes, independent<->valLabelNo; 'rest' has no box -> always
    // shown). Only acts in V mode (D hides all proxies); set gd.data first, then a redraw repaints it.
    function _valTickLabel(cat) { return cat === "dependent" ? valLabelYes : (cat === "independent" ? valLabelNo : null); }
    function syncValLegendFromTicks() {
      if (COLOR_MODE !== "V" || !gd || !gd.data) return;
      VAL_LEGEND_TRACES.forEach(function(ti, i) {
        if (!gd.data[ti]) return;
        var lbl = _valTickLabel(VAL_CATS[i]);
        gd.data[ti].showlegend = (lbl == null) ? true : (tickedVal[lbl] !== false);
      });
    }
    function valAllowed(gene) {
      if (!valCats.length) return true;
      var isV = validatedSet[gene], isD = devalidatedSet[gene];
      if (!isV && !isD) return true;                       // not annotated -> unaffected
      if (isV && tickedVal[valLabelYes] !== false) return true;
      if (isD && tickedVal[valLabelNo] !== false) return true;
      return false;
    }
    // Compound-validation filter (compound-level, mirror of the gene one): the
    // "dependent" tickbox controls compounds in validated_compounds, "independent"
    // controls devalidated_compounds. A compound in neither set is unaffected.
    // Gates in cmpAllowed(), so an unticked box hides those compounds from the
    // panel/count/export and greys genes whose only compounds were hidden.
    var cmpValidatedSet = {};
    (window.__VALIDATED_COMPOUNDS__ || []).forEach(function(c) { cmpValidatedSet[c] = true; });
    var cmpDevalidatedSet = {};
    (window.__DEVALIDATED_COMPOUNDS__ || []).forEach(function(c) { cmpDevalidatedSet[c] = true; });
    var cmpValLabelYes = window.__CMP_VAL_LABEL_YES__ || "Yes";
    var cmpValLabelNo  = window.__CMP_VAL_LABEL_NO__  || "No";
    var cmpValCats = window.__CMP_VALIDATION_CATS__ || [];
    var cmpValDefaults = window.__CMP_VALIDATION_DEFAULTS__ || null;
    var tickedCmpVal = {};
    cmpValCats.forEach(function(c) { tickedCmpVal[c] = cmpValDefaults ? (cmpValDefaults.indexOf(c) !== -1) : true; });
    function cmpValAllowed(c) {
      if (!cmpValCats.length) return true;
      var isV = cmpValidatedSet[c], isD = cmpDevalidatedSet[c];
      if (!isV && !isD) return true;
      if (isV && tickedCmpVal[cmpValLabelYes] !== false) return true;
      if (isD && tickedCmpVal[cmpValLabelNo] !== false) return true;
      return false;
    }
    var gd = document.querySelector(".plotly-graph-div") || document.querySelector(".js-plotly-plot");
    if (!gd) return;

    // Size key: dots grow with the number of compounds a gene is significant in (1…>N).
    // Docked just ABOVE the top-right gene legend (see positionSizeLegend).
    if (sizeEl && Object.keys(GENE_SIZE).length) {
      var _last = SIZE_BUCKETS.length - 1;
      var _items = SIZE_BUCKETS.map(function(px, i) {
        var lab = (i < _last) ? String(i + 1) : ('>' + _last);
        return '<span class="szl-item"><span class="szl-dot" style="width:' + px + 'px;height:' + px +
               'px"></span><span class="szl-n">' + lab + '</span></span>';
      }).join('');
      sizeEl.innerHTML = '<div class="szl-title">size = # significant compounds</div>' +
                         '<div class="szl-row">' + _items + '</div>';
    } else if (sizeEl) {
      sizeEl.style.display = "none";
    }
    // Park the size key just above the native gene legend; re-placed on resize +
    // plotly_afterplot (the legend moves on 2D/3D toggle, relayout, V/D swap).
    function positionSizeLegend() {
      if (!sizeEl || sizeEl.style.display === "none") return positionModebar();
      var lg = gd.querySelector(".legend");
      if (lg) {
        var r = lg.getBoundingClientRect();
        // dock just above the gene legend, left-aligned with it — but clamp so the (wider)
        // size box never runs off the right edge of the window.
        var left = Math.min(r.left, window.innerWidth - sizeEl.offsetWidth - 12);
        sizeEl.style.left = Math.max(8, left) + "px";
        sizeEl.style.top = Math.max(TABH + 8, r.top - sizeEl.offsetHeight - 8) + "px";
        sizeEl.style.right = "auto";
      } else {   // legend not drawn yet — fall back to fixed top-right
        sizeEl.style.top = (TABH + 64) + "px"; sizeEl.style.right = "18px"; sizeEl.style.left = "auto";
      }
      positionModebar();
    }
    // The Plotly modebar (the action buttons) sits just above the size key (else the gene legend), left-aligned with it.
    function positionModebar() {
      var mb = gd.querySelector(".modebar"), ref = sizeEl && sizeEl.style.display !== "none" ? sizeEl : gd.querySelector(".legend");
      if (!mb || !mb.parentNode || !ref) return;
      var r = ref.getBoundingClientRect(), b = mb.parentNode.getBoundingClientRect();
      if (!r.width) return;
      mb.style.left = (Math.max(8, Math.min(r.left, window.innerWidth - mb.offsetWidth - 12)) - b.left) + "px";
      mb.style.right = "auto";
      mb.style.top = Math.max(2, r.top - b.top - mb.offsetHeight - 6) + "px";
    }
    positionSizeLegend();
    window.addEventListener("resize", positionSizeLegend);

    // declared before the display IIFE (which assigns it) so a later var-initializer can't clobber it
    var setMode2DHook = function(two) {};         // set in the display block; switches 2D/3D view
    var setColorModeHook = function(m) {};        // set in the colour block; switches V/D gene colouring
    var savePngHook = function(only, el) {};      // set in the PNG block; saves the plot as a PNG
    var PNG_DPI = window.__PNG_DPI__ || 300;      // the PNG exports: pixels per inch, at the on-screen size
    // the modebar camera saves the plot only; set before the first relayout, which builds the modebar again
    if (window.Plotly) gd._context.modeBarButtons = [
      [{name: "plotOnly", title: "Save the plot only as a PNG (" + PNG_DPI + " dpi)", icon: Plotly.Icons.camera,
        click: function (g, e) { savePngHook(true, e.currentTarget); }}],
      ["zoom3d", "pan3d", "orbitRotation", "tableRotation"], ["resetCameraDefault3d", "resetCameraLastSave3d"]];
    // --- Display: 2D / 3D toggle. 2D = orthographic camera down the SAR (x) axis so only
    // association (y) × MS (z) show; x-axis hidden, rotation locked. Same Scatter3d traces,
    // so every filter / slider / pin / hover interaction is untouched. SAR slider still filters.
    (function () {
      var tg = document.getElementById("disp-toggle");
      if (!tg || !gd || typeof Plotly === "undefined") return;
      var CAM3D = {eye: {x: 1.25, y: 1.25, z: 1.25}, up: {x: 0, y: 0, z: 1},
                   center: {x: 0, y: 0, z: 0}, projection: {type: "perspective"}};
      // Orthographic view; z=-0.40 (eye & center) looks slightly below centre so the plot's top
      // rises to align with the panel top. Viewport-independent, so it holds on any screen.
      var CAM2D = {eye: {x: 2.5, y: 0.0, z: -0.40}, up: {x: 0, y: 0, z: 1},
                   center: {x: 0, y: 0.0, z: -0.40}, projection: {type: "orthographic"}};
      function setMode(two) {
        tg.querySelector(".seg2d").classList.toggle("active", two);
        tg.querySelector(".seg3d").classList.toggle("active", !two);
        Plotly.relayout(gd, {
          "scene.camera": two ? CAM2D : CAM3D,
          "scene.xaxis.visible": !two,
          // 2D: 'pan' lets you drag the plot to reposition it (and scroll to zoom)
          // without rotating out of the flat view; 3D restores rotate (turntable).
          "scene.dragmode": two ? "pan" : "turntable"
        });
        // Re-run the mask (recolor3d = applyRanges) so (a) the 2D depth-bump keeping FBXO31-dependent
        // circles in front is applied in 2D / removed in 3D, and (b) the SAR (x) axis annotation is
        // added/removed. Deferred so it lands after the camera relayout settles (avoids a clobber race).
        setTimeout(function () { recolor3d(); refreshLabelsHook(); }, 0);
      }
      tg.addEventListener("click", function (e) {
        var seg = e.target.closest(".seg");
        var two = seg ? seg.getAttribute("data-mode") === "2D"
                      : !tg.querySelector(".seg2d").classList.contains("active");
        setMode(two);
        if (two) fitBox();   // re-apply the 2D camera pan / domain / legend after the mode switch
      });
      setMode2DHook = setMode;   // let session-load switch the view
      // The plot div starts at Plotly's inline size; the CSS box (.plotly-graph-div) then
      // resizes it — fire a resize so Plotly fills the box, and again on every window resize.
      // fitBox left-aligns the square scene at the box edge (next to the panel), pans the data
      // cube left toward the panel, and places the legend just right of the data (see fitBox).
      function fitBox() {
        if (!(window.Plotly && Plotly.Plots)) return;
        Plotly.Plots.resize(gd);
        var w = gd.clientWidth, h = gd.clientHeight;
        if (!(w && h)) return;
        // Square domain (fx = h/w) left-aligns the plot in the box, right next to the panel;
        // aspectratio 1.15 fills the gl3d scene's internal padding. The gl3d scene still reserves
        // a large internal left margin (the "MS score" title strip) that can't be removed with
        // domain tricks, so the DATA floats ~200px from the panel by default. A camera pan
        // (camera.y) slides the data cube left inside the box (safely clipped at the panel edge).
        // The pan is height-adaptive: bigger plots (tall boxes) have a wider gl3d margin so we
        // can pan more; small/short plots have almost none, so we nudge right (negative) to keep
        // the title from clipping. Legend tracks the data's right edge (which shifts with the pan)
        // so panel|plot|legend stay a tight group; capped so its text never runs off-screen.
        var fx  = Math.min(1, h / w);
        var pan = Math.max(-0.05, Math.min(0.12, (h - 640) * 0.0007));
        var legx = Math.min(fx * 0.90 - pan * 0.30 + 0.02, (w - 235) / w);
        var relayout = {
          "scene.domain.x": [0, fx],
          "scene.aspectmode": "manual", "scene.aspectratio": {x: 1, y: 1.15, z: 1.15},
          // legend.y < 1 leaves room at the top-right for the HTML size-key to dock above it
          "legend.x": legx, "legend.xanchor": "left", "legend.y": 0.88, "legend.yanchor": "top"};
        // The pan is a 2D-only camera move; only apply it in 2D so a window resize in 3D
        // doesn't clobber the turntable camera with the flat ortho view.
        if (tg.querySelector(".seg2d").classList.contains("active")) {
          relayout["scene.camera.eye"] = {x: 2.5, y: pan, z: -0.40};
          relayout["scene.camera.center"] = {x: 0, y: pan, z: -0.40};
        }
        Plotly.relayout(gd, relayout);
      }
      window.addEventListener("resize", fitBox);
      // Default view = 2D (orthographic, centred) on load; session/hash load can still override.
      // Poll until the plot has rendered (_fullLayout) so the relayout + resize land.
      (function initTwoD() { if (gd._fullLayout) { syncValLegendFromTicks(); setMode(true); fitBox(); }
                             else setTimeout(initTwoD, 30); })();
    })();

    // --- Color: V / D toggle. V = colour genes by FBXO31 validation, D = by disease area.
    // The recolouring itself lives in recolor3d (applyRanges); this block flips COLOR_MODE,
    // syncs the pill, swaps the top-right legend (disease areas <-> validation keys), and
    // re-runs the mask so the new colours paint. The legend swap toggles showlegend on the
    // disease-area traces vs the 3 empty validation-key traces (Python sets the load state).
    (function () {
      var tg = document.getElementById("color-toggle");
      function syncUI() {
        if (tg) { tg.querySelector(".segV").classList.toggle("active", COLOR_MODE === "V");
                  tg.querySelector(".segD").classList.toggle("active", COLOR_MODE === "D"); }
      }
      setColorModeHook = function (m) {
        COLOR_MODE = (m === "D") ? "D" : "V";
        syncUI();
        var v = (COLOR_MODE === "V"), _R = window.__RANGES__ || {};
        if (gd && gd.data) {
          (_R.areaTraces || []).forEach(function(ti) { if (gd.data[ti]) gd.data[ti].showlegend = !v; });
          VAL_LEGEND_TRACES.forEach(function(ti) { if (gd.data[ti]) gd.data[ti].showlegend = v; });
        }
        syncValLegendFromTicks();   // in V, re-hide any legend key whose Target-validation box is unticked
        recolor3d();   // applyRanges re-applies the active mode's colours + redraws (picks up showlegend)
      };
      if (tg) tg.addEventListener("click", function (e) {
        var seg = e.target.closest(".seg");
        var v = seg ? seg.getAttribute("data-cmode") === "V" : (COLOR_MODE !== "V");
        setColorModeHook(v ? "V" : "D");
      });
      syncUI();   // reflect the default mode on load (Python sets the initial legend + colours)
    })();

    // --- Labels eye toggle: hide/show the 'other' (non-FBXO31-dependent) gene labels.
    // Flips hideOtherLabels + the closed/open-eye icon, then rebuilds the label layer.
    (function () {
      var tg = document.getElementById("label-toggle");
      if (!tg) return;
      function apply() {
        tg.classList.toggle("off", hideOtherLabels);   // .off swaps to the closed-eye icon (see CSS)
        refreshLabelsHook();                            // redraw scene.annotations with the new rule
      }
      tg.addEventListener("click", function () { hideOtherLabels = !hideOtherLabels; apply(); });
      tg.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); hideOtherLabels = !hideOtherLabels; apply(); }
      });
      tg.classList.toggle("off", hideOtherLabels);   // icon follows labels_default_on; the first applyRanges draws the labels
      setLabelsHook = function(on) { hideOtherLabels = !on; apply(); };
    })();

    // --- PNG exports at PNG_DPI, cut to the non-white part: the PNG button (the plot as shown, with the gene legend
    // and the size key) and the modebar camera (the plot only).
    (function () {
      var btn = document.getElementById("plot-dl");
      if (typeof Plotly === "undefined") return;
      function drawKey(c, el, x, y) {   // the box, dots and texts of the HTML size key, with the top left at (x, y)
        var s = getComputedStyle(el), b = el.getBoundingClientRect(), dx = x - b.left, dy = y - b.top;
        c.fillStyle = s.backgroundColor; c.strokeStyle = s.borderTopColor; c.lineWidth = parseFloat(s.borderTopWidth) || 1;
        c.beginPath(); c.roundRect(b.left + dx, b.top + dy, b.width, b.height, parseFloat(s.borderTopLeftRadius) || 0);
        c.fill(); c.stroke();
        el.querySelectorAll(".szl-dot").forEach(function (d) {
          var r = d.getBoundingClientRect(), t = getComputedStyle(d), w = parseFloat(t.borderTopWidth) || 0;
          c.fillStyle = t.backgroundColor; c.strokeStyle = t.borderTopColor; c.lineWidth = w;
          c.beginPath(); c.arc(r.left + dx + r.width / 2, r.top + dy + r.height / 2, (r.width - w) / 2, 0, 2 * Math.PI);
          c.fill(); if (w) c.stroke();
        });
        el.querySelectorAll(".szl-title, .szl-n").forEach(function (n) {
          var rg = document.createRange(), t = getComputedStyle(n);
          rg.selectNodeContents(n);
          var r = rg.getBoundingClientRect();
          c.fillStyle = t.color; c.font = t.fontWeight + " " + t.fontSize + " " + t.fontFamily;
          c.textAlign = "left"; c.textBaseline = "middle";
          c.fillText(n.textContent, r.left + dx, r.top + dy + r.height / 2);
        });
      }
      function trimWhite(cv, pad) {   // the canvas cut to its non-white part, with pad px around it
        var w = cv.width, h = cv.height, px = cv.getContext("2d").getImageData(0, 0, w, h).data, x0 = w, y0 = h, x1 = -1, y1 = -1;
        for (var y = 0; y < h; y++) for (var x = 0; x < w; x++) {
          var i = (y * w + x) * 4;
          if (px[i] < 245 || px[i + 1] < 245 || px[i + 2] < 245) {
            if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
          }
        }
        if (x1 < 0) return cv;
        x0 = Math.max(0, x0 - pad); y0 = Math.max(0, y0 - pad); x1 = Math.min(w - 1, x1 + pad); y1 = Math.min(h - 1, y1 + pad);
        var out = document.createElement("canvas");
        out.width = x1 - x0 + 1; out.height = y1 - y0 + 1;
        out.getContext("2d").drawImage(cv, x0, y0, out.width, out.height, 0, 0, out.width, out.height);
        return out;
      }
      function tagDpi(blob) {   // the PNG blob with a pHYs chunk (PNG_DPI pixels per inch) after its IHDR chunk
        var ch = new Uint8Array(21), v = new DataView(ch.buffer), ppm = Math.round(PNG_DPI / 0.0254), c = -1;
        v.setUint32(0, 9); ch.set([112, 72, 89, 115], 4); v.setUint32(8, ppm); v.setUint32(12, ppm); ch[16] = 1;
        for (var i = 4; i < 17; i++) { c ^= ch[i]; for (var j = 0; j < 8; j++) c = (c >>> 1) ^ (0xEDB88320 & -(c & 1)); }
        v.setUint32(17, (c ^ -1) >>> 0);
        return new Blob([blob.slice(0, 33), ch, blob.slice(33)], {type: "image/png"});
      }
      function plotPng(only) {   // a promise of the PNG blob; only: the plot without the gene legend and the size key
        var fl = gd._fullLayout, s = fl._size, W = fl.width, H = fl.height, k = PNG_DPI / 96, g = gd.getBoundingClientRect(),
            lay = JSON.parse(JSON.stringify(gd.layout)), lg = gd.querySelector(".legend"), lr = lg && lg.getBoundingClientRect(),
            key = !only && sizeEl && sizeEl.style.display !== "none" && sizeEl.offsetWidth ? sizeEl : null, kx = 0, ky = 0;
        if (only) Object.assign(lay, {showlegend: false, margin: {l: s.l, r: s.r, t: s.t, b: s.b, autoexpand: false}});
        if (key) {   // the key sits above the gene legend, as on screen, but not moved back into the window
          var kr = key.getBoundingClientRect(), dock = lr && lr.width;
          kx = (dock ? lr.left : kr.left) - g.left;
          ky = dock ? Math.max(4, lr.top - g.top - kr.height - 8) : kr.top - g.top;
        }
        return Plotly.toImage({data: gd.data.map(function (t) { return Object.assign({}, t); }),
                               layout: lay, config: {plotGlPixelRatio: k}},
                              {format: "png", width: W, height: H, scale: k})
          .then(function (url) {
            return new Promise(function (ok, no) { var im = new Image(); im.onload = function () { ok(im); }; im.onerror = no; im.src = url; });
          })
          .then(function (im) {
            var cv = document.createElement("canvas"), c = cv.getContext("2d");
            cv.width = W * k; cv.height = H * k;
            c.scale(k, k);
            c.fillStyle = "#fff"; c.fillRect(0, 0, W, H);
            c.drawImage(im, 0, 0, W, H);
            if (key) drawKey(c, key, kx, ky);
            cv = trimWhite(cv, 16 * k);
            return new Promise(function (ok) { cv.toBlob(ok, "image/png"); });
          })
          .then(tagDpi);
      }
      savePngHook = function (only, el) {
        if (el.classList.contains("busy")) return;
        var d = new Date(), p = function (n) { return (n < 10 ? "0" : "") + n; },
            name = "Px_explorer_" + (document.querySelector("#disp-toggle .seg2d.active") ? "2D" : "3D") + (only ? "_plot" : "") + "_"
                 + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + "_" + p(d.getHours()) + p(d.getMinutes()) + ".png",
            types = [{description: "PNG image", accept: {"image/png": [".png"]}}];
        // the save dialog opens at the click (the browser allows it only then); the image follows
        var pick = window.showSaveFilePicker
          ? window.showSaveFilePicker({suggestedName: name, types: types})
              .catch(function (e) { return e && e.name === "AbortError" ? null : undefined; })
          : Promise.resolve(undefined);
        pick.then(function (h) {
          if (h === null) return;   // the user closed the dialog
          el.classList.add("busy");
          return plotPng(only).then(function (b) {
            return h ? h.createWritable().then(function (w) { return w.write(b).then(function () { return w.close(); }); })
                     : saveBlob(b, name, types);
          });
        }).catch(function (e) { console.error("plot PNG:", e); })
          .then(function () { el.classList.remove("busy"); });
      };
      if (btn) {
        btn.title += " (" + PNG_DPI + " dpi)";
        btn.addEventListener("click", function () { savePngHook(false, btn); });
      }
    })();

    var pinned = false;
    var currentGene = "";
    var clickedGene = "";   // gene whose panel is pinned (clicked) -> drawn with a green ring
    var fullArr = [];
    var entries = [];      // [{t: row, idx: absolute index in fullArr}] minus __META__
    var page = 0;
    var volPinIdx = null;  // data-eidx of the compound whose volcano(s) are click-pinned
    var recolor3d = function() {};  // set by the slider block; re-applies gene colouring
    // --- pin / hide state (search boxes + click-to-select) ---
    var pinnedGenes = [];        // gene names pinned directly
    var pinnedCompounds = [];    // compound ids pinned (each pins its target genes)
    var hiddenGenes = [];        // gene names hidden directly (drop from the plot)
    var hiddenCompounds = [];    // compound ids hidden (drop the compound only; its genes stay)
    var showPins = true;         // master "show pinned genes" toggle (UI below the legend)
    var soloPins = false;        // "solo" mode (double-click the toggle): show ONLY pinned genes, hide the rest
    var _hiddenSet = {};         // cache: directly-hidden genes
    var _hiddenCmpSet = {};      // cache: directly-hidden compound ids
    function rebuildHidden() {
      _hiddenSet = {};
      hiddenGenes.forEach(function(g) { _hiddenSet[g] = 1; });
      _hiddenCmpSet = {};
      hiddenCompounds.forEach(function(c) { _hiddenCmpSet[c] = 1; });
    }
    function isHiddenGene(g) { return _hiddenSet[g] === 1; }
    function isHiddenCompound(c) { return _hiddenCmpSet[c] === 1; }
    // effective pinned-gene set = (directly-pinned ∪ pinned-compounds' targets) minus hidden
    function effectivePinSet() {
      var s = {}, cg = window.__COMPOUND_GENES__ || {}, xyz = window.__GENE_XYZ__ || {};
      pinnedCompounds.forEach(function(c) {
        (cg[c] || []).forEach(function(g) { if (xyz[g] && !isHiddenGene(g)) s[g] = 1; });
      });
      pinnedGenes.forEach(function(g) { if (!isHiddenGene(g)) s[g] = 1; });
      return s;
    }
    // Pinned genes actually rendered right now: the full pin set (a pin stays shown
    // regardless of whether it has a compound on the ticked plates/activities), gated
    // by the master showPins toggle. Empty when the toggle is off.
    function shownPinSet() { return showPins ? effectivePinSet() : {}; }
    var clickMode = "";                           // "", "pin", or "hide" (set in the pin/hide block)
    var togglePinGene = function(g) {};           // assigned in the pin/hide block
    var togglePinCompound = function(c) {};
    var toggleHideGene = function(g) {};
    var toggleHideCompound = function(c) {};
    var refreshLabelsHook = function() {};        // set in the range block; rebuilds in-range labels
    var updateCountHook = function() {};          // set in the range block; refreshes the protein/compound tally
    var exportCSVHook = function() { return null; };  // set in the range block; builds the selection CSV
    var applyPinHideHook = function() {};         // set in the pin/hide block; re-renders pins/hides from the arrays
    var buildPinTraceHook = function() {};        // set in the pin block; repaints the pin overlay under current filters
    var applySessionHook = function() {};         // set in the session block; applies a (partial) session/hash state
    var syncPlateUIHook = function() {};          // set in the plate block; re-syncs stem/parent boxes from `ticked`
    var fitZHook = function() { return false; };  // set in the range block; fits the z axis top to the shown genes + pins

    // A gene is "active" under the current Plate + Activity ticks if it has at
    // least one compound whose plate AND activity are both ticked. Used to grey
    // out genes that have no compound on the selected plates/activities.
    function geneHasVisibleCompound(gene) {
      var arr = (window.__GENE_COMPOUNDS__ || {})[gene];
      if (!arr) return false;
      for (var i = 0; i < arr.length; i++) {
        var t = arr[i];
        if (!t || t[0] === "__META__") continue;
        if (!cmpAllowed(t)) continue;
        if (Array.isArray(t[3])) {
          for (var j = 0; j < t[3].length; j++) {
            var pl = t[3][j];
            if (pl[6] && !pl[11]) continue;   // completion (context) rows don't make a gene "have a compound"; a tested target does
            var plateOk = (!plates.length) || ticked[pl[0]];
            var actOk = (!activities.length) || !pl[3] || tickedAct[pl[3]];
            if (plateOk && actOk && msOk(pl)) return true;
          }
        } else {
          return true;   // single-volcano (non-plate) entry — always counts
        }
      }
      return false;
    }

    // Collect this gene's DISTINCT visible compound ids (passing class+plate+activity)
    // into `out` (used as a set), so the range panel can total compounds across the
    // in-range proteins without double-counting a compound that hits several genes.
    function collectVisibleCompounds(gene, out) {
      var arr = (window.__GENE_COMPOUNDS__ || {})[gene];
      if (!arr) return;
      for (var i = 0; i < arr.length; i++) {
        var t = arr[i];
        if (!t || t[0] === "__META__") continue;
        if (entryVisible(t)) out[t[0]] = 1;
      }
    }

    // Gather (Batch Molecule-Batch ID -> set of genes) for a gene's visible compounds,
    // honouring class/plate/activity filters (mbid lives at plate-row index 5, falling
    // back to the compound id). Feeds the Download-selection CSV.
    function collectExport(gene, map) {
      var arr = (window.__GENE_COMPOUNDS__ || {})[gene];
      if (!arr) return;
      for (var i = 0; i < arr.length; i++) {
        var t = arr[i];
        if (!t || t[0] === "__META__" || !cmpAllowed(t)) continue;
        if (isPaged(t)) {
          var vis = visPlates(t);   // plate-rows: [plate, logfc, volcano, activity, n_genes, mbid, is_completion]
          for (var j = 0; j < vis.length; j++) {
            var pl = vis[j];
            if (pl[6]) continue;   // completion rows are display-only context, not exported hits
            var bid = pl[5] || t[0], plate = pl[0] || "", act = pl[3] || "";
            var key = JSON.stringify([bid, plate, act]);
            (map[key] || (map[key] = {bid: bid, plate: plate, act: act, genes: {}})).genes[gene] = 1;
          }
        } else {
          var k2 = JSON.stringify([t[0], "", ""]);
          (map[k2] || (map[k2] = {bid: t[0], plate: "", act: "", genes: {}})).genes[gene] = 1;
        }
      }
    }

    // --- plate-aware helpers ---
    // A compound entry's volcano slot (t[3]) is either:
    //   * an Array of [plate, logfc, volcano_b64, activity]  (plate-aware FBX mode), or
    //   * a base64 string                                    (single-volcano legacy mode).
    // A plate-row is visible only if BOTH its plate and its activity are ticked.
    function isPaged(t) { return Array.isArray(t[3]); }
    // A plate-row passes the MS slider if its per-compound MS score (pl[8]) is in the window.
    function msOk(pl) {
      var v = pl[8];
      // No score (a hit absent from the mscore table) can't clear an MS threshold — it passes ONLY when
      // the MS filter is fully open (both handles at the extremes), so it never leaks past a real cutoff.
      if (v == null) return msLo === -Infinity && msHi === Infinity;
      return v >= msLo && v <= msHi;
    }
    // pl[6] flags a validation-stem "completion" row — a condition (e.g. KO) where the gene
    // is NOT significant, shown only so the WT/MLN/KO volcanoes stay side-by-side complete.
    // Real (hit) rows obey the plate + activity ticks; completion rows ride along whenever
    // their plate is ticked AND their stem has a visible real hit for this compound (they
    // bypass the activity filter so an off-activity KO still appears next to its WT hit).
    // pl[11] flags a validation-target row (the REPORT names this gene as a target of the
    // experiment): on a ticked plate it opens its stem like a hit, so a negative result shows.
    function visPlates(t) {
      var real = t[3].filter(function(pl) {
        return !pl[6] && ticked[pl[0]] && (!activities.length || !pl[3] || tickedAct[pl[3]]) && msOk(pl);
      });
      if (real.length === t[3].length) return real;   // all rows plainly visible -> fast path
      var okStems = {};
      real.forEach(function(pl) { if (isValidationPlate(pl[0])) okStems[valStemOf(pl[0])] = 1; });
      t[3].forEach(function(pl) { if (pl[11] && ticked[pl[0]] && msOk(pl)) okStems[valStemOf(pl[0])] = 1; });   // tested target
      var hasStem = Object.keys(okStems).length > 0;
      var out = real.slice(), inOut = new Set(real);
      // completion rows ride along a visible stem (bypass activity filter); primary handled below
      t[3].forEach(function(pl) {
        if (pl[6] && !isPrimaryPlate(pl) && ticked[pl[0]] && okStems[valStemOf(pl[0])] && !inOut.has(pl)) {
          out.push(pl); inOut.add(pl);
        }
      });
      // primary-screen rows: visible whenever the compound has a visible validation stem,
      // regardless of their own dated-plate tick (they're tied to the stem, not the Plates filter)
      if (hasStem) t[3].forEach(function(pl) {
        if (isPrimaryPlate(pl) && !inOut.has(pl)) { out.push(pl); inOut.add(pl); }
      });
      return out;
    }
    function entryVisible(t) {
      if (!cmpAllowed(t)) return false;
      if (isPaged(t)) return visPlates(t).length > 0;
      return true;
    }
    function bestLogfc(pls) {
      var b = null;
      pls.forEach(function(pl) {
        var v = parseFloat(pl[1]);
        if (!isNaN(v) && (b === null || v < b)) b = v;
      });
      return b === null ? '' : b.toFixed(2);
    }

    function rbEsc(s) {
      return String(s == null ? '' : s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }
    function renderResearch(gene) {
      if (!researchBox) return;
      var r = research[gene];
      if (!r) { researchBox.style.display = "none"; return; }
      var conf = (r.confidence || '').toLowerCase();
      var cc = conf.indexOf('high') >= 0 ? '#2A9D8F'
             : conf.indexOf('low') >= 0 ? '#E63946' : '#E9A23B';
      function sec(lab, val) {
        if (val == null || val === '' || val.length === 0) return '';
        var txt = Array.isArray(val) ? val.map(rbEsc).join(', ') : rbEsc(val);
        return '<div class="rb-sec"><span class="rb-lab">' + lab + ':</span> ' + txt + '</div>';
      }
      var html = '<div class="rb-head"><span class="rb-gene">'
               + rbEsc(r.gene_name || gene) + '</span>'
               + (r.confidence ? '<span class="rb-conf" style="background:' + cc + ';">'
                                 + rbEsc(r.confidence) + ' conf</span>' : '')
               + (r.target_class ? '<span class="rb-class">' + rbEsc(r.target_class) + '</span>' : '')
               + '</div>';
      html += sec('LoF benefit', r.lof_therapeutic_benefit);
      html += sec('Degrader vs inhibitor', r.degrader_vs_inhibitor_rationale);
      html += sec('Degrader feasibility', r.degrader_feasibility);
      html += sec('DepMap dependency', r.depmap_dependency);
      html += sec('Top indications', r.opentargets_top_indications);
      html += sec('Existing degraders', r.existing_degraders);
      html += sec('Safety flags', r.safety_flags);
      html += sec('Biology', r.biology_rationale);
      if (Array.isArray(r.sources) && r.sources.length) {
        var links = r.sources.map(function(u, i) {
          return '<a href="' + rbEsc(u) + '" target="_blank" rel="noopener">[' + (i + 1) + ']</a>';
        }).join('');
        html += '<div class="rb-sec rb-src"><span class="rb-lab">Sources:</span> ' + links + '</div>';
      }
      researchBox.innerHTML = html;
      researchBox.style.display = "block";
    }

    function renderPage() {
      // Filter to compounds visible under the currently-ticked plates (Option B:
      // the list itself shrinks/grows with the plate selection).
      var vis = entries.filter(function(e) { return entryVisible(e.t); });
      var total = vis.length;
      var pages = Math.max(1, Math.ceil(total / pageSize));
      if (page < 0) page = 0;
      if (page > pages - 1) page = pages - 1;
      var slice = vis.slice(page * pageSize, page * pageSize + pageSize);
      var html = "";
      for (var i = 0; i < slice.length; i++) {
        var t = slice[i].t, eidx = slice[i].idx;
        var _tm = window.__THUMB_MODE__ || "b64", _td = window.__THUMB_DIR__ || "srb_png";
        var img = t[1]
          ? (_tm === "path"
               ? '<img loading="lazy" src="' + _td + '/' + t[1] + '.png" draggable="false"/>'
               : '<img src="data:image/png;base64,' + t[1] + '" draggable="false"/>')
          : '<div class="noimg">(no structure)</div>';
        var lf, note;
        if (isPaged(t)) {
          var vps = visPlates(t);
          lf = bestLogfc(vps);
          note = vps.length > 1
            ? (vps.length + ' plates')
            : (vps.length === 1 ? vps[0][0] : '');
        } else {
          lf = t[2];
          note = t[5] || '';
        }
        html += '<div class="cell" data-eidx="' + eidx + '" data-cmp="' + (t[0] || '') + '">'
              + img
              + '<div class="cap"><b>' + (t[0] || '') + '</b>'
              + (t[4] ? ' ' + t[4] : '')
              + (lf ? '<br>logfc ' + lf : '')
              + (note ? '<br><span class="pl">' + note + '</span>' : '')
              + '</div></div>';
      }
      row.innerHTML = total ? html
        : '<div class="empty">no compounds on the selected plate(s)</div>';
      if (pages > 1) {
        pager.style.display = "flex";
        indEl.textContent = "page " + (page + 1) + "/" + pages + " · " + total + " compounds";
        prevB.classList.toggle("disabled", page === 0);
        nextB.classList.toggle("disabled", page === pages - 1);
      } else {
        pager.style.display = "none";
      }
      volPinIdx = null;          // re-render (page/plate change) clears the volcano pin
      syncVolSearch();
      volBox.style.display = "none";
      volBox.innerHTML = "";
    }

    var GENE_COMPOUNDS = window.__GENE_COMPOUNDS__ || {};
    function render(p) {
      if (!p) return false;
      // customdata is now the gene name (string); the entries live in the map.
      var gene = (typeof p.customdata === "string" && p.customdata)
                 ? p.customdata
                 : ((p.data && p.data.text && p.data.text[p.pointNumber]) || "");
      if (!gene) return false;
      var arr = GENE_COMPOUNDS[gene];
      if (!arr || !arr.length) return false;
      var metaTxt = "";
      var ents = [];
      for (var i = 0; i < arr.length; i++) {
        var t = arr[i];
        if (!t) continue;
        if (t[0] === "__META__") { metaTxt = t[2] || ""; continue; }
        ents.push({t: t, idx: i});
      }
      if (!ents.length) return false;
      currentGene = gene;
      fullArr = arr;
      entries = ents;
      page = 0;
      gn.textContent = gene;
      meta.textContent = metaTxt;
      renderPage();
      renderResearch(gene);
      return true;
    }
    function unpin() {
      pinned = false;
      clickedGene = "";   // clear the clicked-gene green ring
      volPinIdx = null;
      syncVolSearch();
      box.classList.remove("pinned");
      box.style.display = "none";
      volBox.style.display = "none";
      if (researchBox) { researchBox.classList.remove("pinned"); researchBox.style.display = "none"; }
      recolor3d();        // repaint so the green ring reverts to its category colour
    }
    function goPage(delta) {
      var vis = entries.filter(function(e) { return entryVisible(e.t); });
      var pages = Math.max(1, Math.ceil(vis.length / pageSize));
      var np = page + delta;
      if (np < 0 || np > pages - 1) return;
      page = np;
      renderPage();
    }
    prevB.addEventListener("click", function(e) { e.stopPropagation(); goPage(-1); });
    nextB.addEventListener("click", function(e) { e.stopPropagation(); goPage(1); });

    // Build the volcano HTML for a compound cell: one labelled volcano per ticked
    // plate where it passed (plate-aware), or a single volcano (legacy). "" if none.
    // Volcano <img> source: a relative PNG path (cached-folder mode) or an inline
    // base64 blob (embedded mode), per window.__VOLCANO_MODE__. loading="lazy" so
    // the browser only fetches each PNG when its panel is actually shown.
    var VMODE = window.__VOLCANO_MODE__ || "b64";
    var VBASE = window.__VOLCANO_BASE__ || "";   // shared dir prefix, factored out of each row
    function vimg(v) {
      // 'svg' -> interactive <object> (native <title> tooltips on significant
      // points); 'path' -> external PNG <img>; 'b64' -> inline PNG <img>.
      // External modes store only the filename; prepend the shared base here.
      if (VMODE === "svg") {
        var d = VBASE ? VBASE + "/" + v : v;
        return '<object class="vobj" type="image/svg+xml" data="' + d + '" data-vfn="' + v + '"></object>';
      }
      if (VMODE === "path") {
        var p = VBASE ? VBASE + "/" + v : v;
        return '<img loading="lazy" src="' + p + '"/>';
      }
      return '<img loading="lazy" src="' + ("data:image/png;base64," + v) + '"/>';
    }
    // The download icon of the volcanoes and the ubiquitinomics plots (.vdl -> saveVolcanoPng)
    var VDL_ICON = '<svg viewBox="0 0 16 16" width="12" height="12"><path d="M8 2v8M4.5 6.5 8 10l3.5-3.5M3 13.5h10" '
                 + 'fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    // Volcano element = the shared per-experiment base <object> wrapped so the focal-gene ring
    // (pl[9] = [fx,fy], drawn client-side by placeRings) can be overlaid on top. '' -> no volcano.
    function volEl(pl, gene) {
      if (!pl[2]) return '<div class="vmiss">(no volcano)</div>';
      var pos = pl[9];
      var attr = (pos && pos.length === 2) ? ' data-fx="' + pos[0] + '" data-fy="' + pos[1] + '"' : '';
      var dl = VMODE === "svg" ? '<span class="vdl" title="Save this volcano as PNG">' + VDL_ICON + '</span>' : '';
      return '<div class="vwrap" data-g="' + rbEsc(gene) + '"' + attr + '>' + vimg(pl[2]) + dl + '</div>';
    }
    // The volcanoes of entry t for `gene`: the plate-rows vps grouped into validation stems (the primary screen
    // first), then the other plates stacked. The Explorer passes the visible rows, the Compound tab the rows of
    // the ticked plate kinds.
    function volcanoHtml(t, vps, gene, cmp) {
      var html = "";
      if (isPaged(t)) {
        if (!vps.length) return "";
        // Validation plates: group by stem, conditions side by side (WT/MLN/KO) so the gene's
        // location can be compared across the same plate's conditions at a glance. The compound's
        // broad primary-screen volcano (pl[10]) is prepended as the stem's LEFT-most cell so the
        // hover-trace links primary -> WT -> KO.
        var valRows = vps.filter(function(pl) { return isValidationPlate(pl[0]); });
        var primaryRows = vps.filter(isPrimaryPlate);
        var normRows = vps.filter(function(pl) { return !isValidationPlate(pl[0]) && !isPrimaryPlate(pl); });
        // one .vcell (data-vk drives the trace); `lead` labels/styles the primary-screen cell
        function vcell(pl, lead) {
          var act = pl[3] ? ' · ' + pl[3] : '';
          var ns = pl[6] ? ' <span class="vns">not significant</span>' : '';
          var lbl = lead ? 'primary screen' : (valSufOf(pl[0]) || pl[0]);
          return '<div class="vcell' + (pl[6] ? ' vcomp' : '') + (lead ? ' vprimary' : '') + '" data-vk="' + (pl[7] || '') + '">'
               + '<div class="vlabel">' + lbl + (pl[1] ? ' (logfc ' + pl[1] + ')' : '') + act + ns + '</div>'
               + volEl(pl, gene) + '</div>';
        }
        var groups = {}, gorder = [];
        valRows.forEach(function(pl) {
          var st = valStemOf(pl[0]);
          if (!groups[st]) { groups[st] = []; gorder.push(st); }
          groups[st].push(pl);
        });
        gorder.sort(function(a, b) { return a < b ? -1 : (a > b ? 1 : 0); });
        gorder.forEach(function(st) {
          groups[st].sort(function(a, b) { return valRank(a[0]) - valRank(b[0]); });
          html += '<div class="vstem-lab">' + gene + ' · ' + (groups[st][0][5] || cmp)
                + ' · ' + st + '</div><div class="vstem">';
          primaryRows.forEach(function(pl) { html += vcell(pl, true); });   // primary screen first
          groups[st].forEach(function(pl) { html += vcell(pl, false); });
          html += '</div>';
        });
        // No visible stem but a primary row survived (its own plate is ticked): show it stacked.
        if (!gorder.length) normRows = normRows.concat(primaryRows);
        // Non-validation (dated) plates: stacked, one per row, as before.
        normRows.forEach(function(pl) {
          var act = pl[3] ? ' · ' + pl[3] : '';
          var ng = pl[4] ? ' (' + pl[4] + ' genes)' : '';
          var cid = pl[5] || cmp;   // MoleculeBatchID (per plate) when available, else compound
          html += '<div class="vlabel">' + gene + ' · ' + cid + ' · '
                + pl[0] + act + (pl[1] ? ' (logfc ' + pl[1] + ')' : '') + ng
                + (pl[6] ? ' <span class="vns">not significant</span>' : '') + '</div>';
          html += volEl(pl, gene);
        });
      } else {
        if (!t[3]) return "";
        html = '<div class="vlabel">' + gene + ' · ' + cmp + '</div>' + vimg(t[3]);
      }
      return html;
    }
    function buildVolcanoHtml(cell) {
      var t = fullArr[parseInt(cell.getAttribute("data-eidx"), 10)];
      if (!t) return "";
      return volcanoHtml(t, isPaged(t) ? visPlates(t) : null, currentGene, cell.getAttribute("data-cmp") || "");
    }
    function showVolcano(cell) {
      var html = buildVolcanoHtml(cell);
      if (!html) { volBox.style.display = "none"; return; }
      volBox.innerHTML = html;
      volBox.style.display = "block";
      wireVolcanoes(volBox);
    }
    // After the volcanoes under root are in the page: the stem hover-trace, the rings and the pins (again as each SVG loads).
    function wireVolcanoes(root) {
      traceStems(root);
      placeRings();
      root.querySelectorAll("object.vobj").forEach(function(o) { o.addEventListener("load", placeRings); });
      setTimeout(placeRings, 200);
    }
    // Hover-any-gene trace across a WT/MLN/KO stem. Every significant-down gene point in a
    // stem's volcanoes is a hover-target; hovering one draws a polyline connecting that gene's
    // position across the stem's conditions (incl. where it's no longer significant — e.g.
    // suppressed in WT, gone in KO). Positions come from injected __STEM_TRACE__ (keyed by
    // contrast id), so it works over http AND file:// (no reading into the <object> SVG).
    var SVGNS = "http://www.w3.org/2000/svg";
    var STEM_TRACE = window.__STEM_TRACE__ || {};

    // (fx, fy) fraction of a volcano image -> position within the vstem content box, accounting
    // for the SVG letterboxing (preserveAspectRatio "meet") into the fixed <object> box.
    function fracToPos(obj, fx, fy, aspect, vstem, stemRect) {
      var ob = obj.getBoundingClientRect();
      if (!ob.width || !ob.height) return null;
      var boxA = ob.width / ob.height, rw, rh, offx, offy;
      if (aspect > boxA) { rw = ob.width; rh = ob.width / aspect; offx = 0; offy = (ob.height - rh) / 2; }
      else { rh = ob.height; rw = ob.height * aspect; offy = 0; offx = (ob.width - rw) / 2; }
      return {x: ob.left + offx + fx * rw - stemRect.left + vstem.scrollLeft,
              y: ob.top  + offy + fy * rh - stemRect.top};
    }
    function stemOverlay(vstem) {
      var svg = vstem.querySelector(":scope > .vstem-trace");
      if (!svg) { svg = document.createElementNS(SVGNS, "svg");
                  svg.setAttribute("class", "vstem-trace"); vstem.appendChild(svg); }
      svg.setAttribute("width", vstem.scrollWidth);
      svg.setAttribute("height", vstem.clientHeight);
      return svg;
    }
    function clearTrace(vstem) {
      var svg = vstem.querySelector(":scope > .vstem-trace");
      if (svg) while (svg.firstChild) svg.removeChild(svg.firstChild);
    }
    // Draw `gene`'s connecting line across this stem's condition volcanoes.
    function traceGene(vstem, gene) {
      var svg = stemOverlay(vstem);
      while (svg.firstChild) svg.removeChild(svg.firstChild);
      var stemRect = vstem.getBoundingClientRect(), pts = [];
      vstem.querySelectorAll(".vcell").forEach(function(cell) {
        var vk = cell.getAttribute("data-vk"); if (!vk) return;
        var e = (STEM_TRACE[vk] || {})[gene]; if (!e) return;
        var obj = cell.querySelector("object.vobj"); if (!obj) return;
        var p = fracToPos(obj, e[0], e[1], e[2] || 1, vstem, stemRect);
        if (p) pts.push(p);
      });
      if (!pts.length) return;
      if (pts.length >= 2) {
        var pl = document.createElementNS(SVGNS, "polyline");
        pl.setAttribute("points", pts.map(function(p) { return p.x.toFixed(1) + "," + p.y.toFixed(1); }).join(" "));
        pl.setAttribute("fill", "none"); pl.setAttribute("stroke", "#1D6FB8");
        pl.setAttribute("stroke-width", "2"); pl.setAttribute("stroke-linejoin", "round");
        pl.setAttribute("stroke-linecap", "round"); pl.setAttribute("opacity", "0.95");
        svg.appendChild(pl);
      }
      pts.forEach(function(p) {
        var c = document.createElementNS(SVGNS, "circle");
        c.setAttribute("cx", p.x.toFixed(1)); c.setAttribute("cy", p.y.toFixed(1)); c.setAttribute("r", "4");
        c.setAttribute("fill", "none"); c.setAttribute("stroke", "#1D6FB8"); c.setAttribute("stroke-width", "2");
        svg.appendChild(c);
      });
      var lab = document.createElementNS(SVGNS, "text");
      lab.setAttribute("x", (pts[0].x + 6).toFixed(1)); lab.setAttribute("y", (pts[0].y - 6).toFixed(1));
      lab.setAttribute("font-size", "11"); lab.setAttribute("font-weight", "700"); lab.setAttribute("fill", "#1D3557");
      lab.textContent = gene;
      svg.appendChild(lab);
    }
    // Place an invisible hover-target over each significant-down gene point in the stem.
    function placeHotspots(vstem) {
      var old = vstem.querySelectorAll(":scope > .vhot");
      for (var i = 0; i < old.length; i++) old[i].remove();
      stemOverlay(vstem);
      var stemRect = vstem.getBoundingClientRect();
      vstem.querySelectorAll(".vcell").forEach(function(cell) {
        var vk = cell.getAttribute("data-vk"); if (!vk) return;
        var genes = STEM_TRACE[vk]; if (!genes) return;
        var obj = cell.querySelector("object.vobj"); if (!obj) return;
        Object.keys(genes).forEach(function(g) {
          var e = genes[g]; if (!e[3]) return;   // isHit only -> a real point here, so hoverable
          var p = fracToPos(obj, e[0], e[1], e[2] || 1, vstem, stemRect);
          if (!p) return;
          var h = document.createElement("div");
          h.className = "vhot"; h.title = g;
          h.style.left = (p.x - 7) + "px"; h.style.top = (p.y - 7) + "px";
          h.addEventListener("mouseenter", function() { traceGene(vstem, g); });
          vstem.appendChild(h);
        });
      });
    }
    function refreshStems() { document.querySelectorAll(".vstem").forEach(placeHotspots); }   // the Explorer + the open table rows
    function traceStems(root) {
      refreshStems();
      // <object> SVGs need layout before their rects are valid — re-place as they load + a few passes
      root.querySelectorAll("object.vobj").forEach(function(obj) {
        obj.addEventListener("load", refreshStems);
      });
      setTimeout(refreshStems, 150);
      setTimeout(refreshStems, 450);
    }
    // Focal-gene ring, drawn client-side on the shared per-experiment base. The base image
    // holds only the grey cloud + significant points (deduped across genes); the ring + gene
    // label are overlaid here at pl[9] = [fx, fy] (fraction of the square base image).
    function ringFor(obj, fx, fy) {
      var w = obj.clientWidth, h = obj.clientHeight;
      if (!w || !h) return null;
      var s = Math.min(w, h), ox = (w - s) / 2, oy = (h - s) / 2;   // square base letterboxed into the box
      return {x: ox + fx * s, y: oy + fy * s, w: w, h: h};
    }
    // --- volcano gene search (2026-11-04): a gene pinned here shows on every volcano like a hit ---
    // Positions: <volcano dir>/gpos/<image hash>.<VPOS.id>.js, one per image, loaded by <script> (works on
    // file:// too) only while a gene is pinned: (axes x, axes y) x 254 per gene of VPOS.genes, 255 = not measured.
    var VPOS = window.__VPOS__ || null;
    var vposIdx = {}, vposUp = {}, vposImg = {}, vposWait = {}, volPins = [];   // pins stay across ligands and genes
    if (VPOS) VPOS.genes.forEach(function(g, i) { vposIdx[g] = i; vposUp[g.toUpperCase()] = g; });
    // --- Ubiquitinomics plots of the Compound tab (2026-12-02): __UBI__ = {base, axrect, up, exp: [[image, title], ...],
    // bat: {batch: [exp index, ...]}, genes}. The sites of a plot: <base>/upos/<image hash>.js, loaded by <script> when an
    // open row shows the plot: __uposAdd(image, [xmin, xmax, ymin, ymax], {gene: [[site, logfc, log10 SE], ...]}).
    // A gene of UBI.genes (no volcano measures it) joins the search index after the volcano genes: not measured there.
    var UBI = window.__UBI__ || null;
    var uposImg = {}, uposWait = {}, UCOL_ROW = "#d62728", UCOL_PIN = "#1D3557";
    if (VPOS && UBI) UBI.genes.forEach(function(g) { vposIdx[g] = VPOS.genes.length; vposUp[g.toUpperCase()] = g; VPOS.genes.push(g); });
    window.__uposAdd = function(fn, lim, genes) {
      uposImg[fn] = {lim: lim, g: genes};
      placeRings();
    };
    function loadUpos(fn) {
      if (uposWait[fn]) return;
      uposWait[fn] = 1;
      var s = document.createElement("script");
      s.src = UBI.base + "/upos/" + fn.replace(/[.]svg$/, "") + ".js";
      document.head.appendChild(s);
    }
    var VCOL_DN = "#ff0051", VCOL_UP = "#008bfb";   // the colours of significant points in the volcano images
    window.__vposAdd = function(fn, ymax, b64) {
      var s = atob(b64), q = new Uint8Array(s.length);
      for (var i = 0; i < s.length; i++) q[i] = s.charCodeAt(i);
      vposImg[fn] = {ymax: ymax, q: q};
      placeRings();
    };
    function loadVpos(fn) {
      if (vposImg[fn] || vposWait[fn]) return;
      vposWait[fn] = 1;
      var s = document.createElement("script");
      s.src = (VBASE ? VBASE + "/" : "") + "gpos/" + fn.replace(/[.]svg$/, "") + "." + VPOS.id + ".js";
      document.head.appendChild(s);
    }
    // The pinned genes on one image: marks [{g, fx, fy, col, tip}] (fractions of the image) + the genes not
    // measured there. Empty while the image's positions load.
    function volPinMarks(fn) {
      var out = {marks: [], miss: []};
      if (!VPOS || !volPins.length || !fn) return out;
      var d = vposImg[fn];
      if (!d) { loadVpos(fn); return out; }
      var A = VPOS.axrect, X = VPOS.xlim;
      volPins.forEach(function(g) {
        var i = vposIdx[g], ax = 2 * i + 1 < d.q.length ? d.q[2 * i] : 255, ay = d.q[2 * i + 1];
        if (ax === 255) { out.miss.push(g); return; }
        var lfc = X[0] + ax / 254 * (X[1] - X[0]), nlp = ay / 254 * d.ymax;
        var lt = ax === 0 ? "< " + X[0] : (ax === 254 ? "> " + X[1] : "≈ " + lfc.toFixed(1));
        out.marks.push({g: g, fx: A[0] + ax / 254 * (A[2] - A[0]), fy: 1 - (A[1] + ay / 254 * (A[3] - A[1])),
                        col: lfc < 0 ? VCOL_DN : VCOL_UP,
                        tip: g + " · logfc " + lt + " · p ≈ " + Math.pow(10, -nlp).toExponential(1)});
      });
      return out;
    }
    function svgEl(tag, at) {
      var e = document.createElementNS(SVGNS, tag);
      Object.keys(at).forEach(function(k) { e.setAttribute(k, at[k]); });
      return e;
    }
    // The overlay of each volcano: the focal gene's ring + label (pl[9]), then the pinned genes like hits.
    function placeRings() {
      document.querySelectorAll(".vwrap").forEach(function(wrap) {
        var obj = wrap.querySelector("object.vobj"); if (!obj) return;
        var box = ringFor(obj, 0, 0); if (!box) return;
        var svg = wrap.querySelector(":scope > .vringsvg");
        if (!svg) { svg = svgEl("svg", {"class": "vringsvg"}); wrap.appendChild(svg); }
        svg.setAttribute("width", box.w); svg.setAttribute("height", box.h);
        while (svg.firstChild) svg.removeChild(svg.firstChild);
        var fx = parseFloat(wrap.getAttribute("data-fx")), fy = parseFloat(wrap.getAttribute("data-fy"));
        var ring = !isNaN(fx) && !isNaN(fy), fg = wrap.getAttribute("data-g") || currentGene;
        if (ring) {   // gene absent here -> no ring
          var p = ringFor(obj, fx, fy), left = fx > 0.7, tx = left ? p.x - 9 : p.x + 9;
          svg.appendChild(svgEl("circle", {cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: 6, fill: "none",
                                           stroke: "#000", "stroke-width": 1.5}));
          svg.appendChild(svgEl("line", {x1: p.x.toFixed(1), y1: p.y.toFixed(1), x2: tx.toFixed(1),
                                         y2: (p.y - 6).toFixed(1), stroke: "#000", "stroke-width": 0.7}));
          var t = svgEl("text", {x: tx.toFixed(1), y: (p.y - 8).toFixed(1), "text-anchor": left ? "end" : "start",
                                 "font-size": 11, "font-weight": 700, fill: "#000"});
          t.textContent = fg;
          svg.appendChild(t);
        }
        var pm = volPinMarks(obj.getAttribute("data-vfn"));
        pm.marks.forEach(function(m) {
          var q = ringFor(obj, m.fx, m.fy), lft = m.fx > 0.7;
          svg.appendChild(svgEl("circle", {cx: q.x.toFixed(1), cy: q.y.toFixed(1), r: 4, fill: m.col,
                                           stroke: "#fff", "stroke-width": 0.8}));
          if (!(ring && m.g === fg)) {   // the focal gene keeps the ring's label only
            var l = svgEl("text", {x: (lft ? q.x - 6 : q.x + 6).toFixed(1), y: (q.y - 5).toFixed(1),
                                   "text-anchor": lft ? "end" : "start", "font-size": 10, "font-weight": 700, fill: "#000"});
            l.textContent = m.g;
            svg.appendChild(l);
          }
          var h = svgEl("circle", {cx: q.x.toFixed(1), cy: q.y.toFixed(1), r: 8, fill: "transparent", "class": "vpin-hit"});
          var tt = svgEl("title", {});
          tt.textContent = m.tip;
          h.appendChild(tt);
          svg.appendChild(h);
        });
        if (pm.miss.length) {
          var a = ringFor(obj, VPOS.axrect[0], 1 - VPOS.axrect[3]);
          var n = svgEl("text", {x: (a.x + 4).toFixed(1), y: (a.y + 11).toFixed(1), "font-size": 10,
                                 "font-style": "italic", fill: "#888"});
          n.textContent = "not measured: " + pm.miss.join(", ");
          svg.appendChild(n);
        }
      });
      if (UBI) placeUbi();
    }
    // The sites on one ubiquitinomics plot: marks [{s, fx, fy, col}] (s = [site, logfc, log10 SE]; fractions of the
    // image), the row's gene in red first (none in a "-" row), then the pinned genes; miss = the genes without a site.
    // null while they load.
    function ubiMarks(wrap) {
      var fn = wrap.querySelector("object.vobj").getAttribute("data-ufn"), d = uposImg[fn];
      if (!d) { loadUpos(fn); return null; }
      var A = UBI.axrect, L = d.lim, g = wrap.getAttribute("data-g"), out = {marks: [], miss: []};
      (g === "-" ? [] : [g]).concat(volPins.filter(function(p) { return p !== g; })).forEach(function(gene) {
        if (!d.g[gene]) { out.miss.push(gene); return; }
        d.g[gene].forEach(function(s) {
          out.marks.push({s: s, col: gene === g ? UCOL_ROW : UCOL_PIN, fx: A[0] + (s[1] - L[0]) / (L[1] - L[0]) * (A[2] - A[0]),
                          fy: 1 - (A[1] + (s[2] - L[2]) / (L[3] - L[2]) * (A[3] - A[1]))});
        });
      });
      return out;
    }
    // The overlay of each ubiquitinomics plot: the sites of ubiMarks with their names; "no site:" names the genes
    // without a site in the plot.
    function placeUbi() {
      document.querySelectorAll(".uwrap").forEach(function(wrap) {
        var obj = wrap.querySelector("object.vobj"), box = obj && ringFor(obj, 0, 0); if (!box) return;
        var svg = wrap.querySelector(":scope > .vringsvg");
        if (!svg) { svg = svgEl("svg", {"class": "vringsvg"}); wrap.appendChild(svg); }
        svg.setAttribute("width", box.w); svg.setAttribute("height", box.h);
        while (svg.firstChild) svg.removeChild(svg.firstChild);
        var um = ubiMarks(wrap), A = UBI.axrect; if (!um) return;
        um.marks.forEach(function(m) {
          var s = m.s, p = ringFor(obj, m.fx, m.fy), lft = m.fx > 0.7;
          svg.appendChild(svgEl("circle", {cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: 3.5, fill: m.col, stroke: "#fff",
                                           "stroke-width": 0.8}));
          var t = svgEl("text", {x: (lft ? p.x - 5 : p.x + 5).toFixed(1), y: (p.y - 4).toFixed(1),
                                 "text-anchor": lft ? "end" : "start", "font-size": 9, "font-weight": 700, fill: m.col});
          t.textContent = s[0];
          svg.appendChild(t);
          var h = svgEl("circle", {cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: 7, fill: "transparent", "class": "vpin-hit"}),
              tt = svgEl("title", {});
          tt.textContent = s[0] + " · logfc " + s[1].toFixed(2) + " · SE " + Math.pow(10, s[2]).toPrecision(2);
          h.appendChild(tt);
          svg.appendChild(h);
        });
        if (um.miss.length) {
          var a = ringFor(obj, A[0], 1 - A[3]), n = svgEl("text", {x: (a.x + 4).toFixed(1), y: (a.y + 11).toFixed(1),
                                                                  "font-size": 10, "font-style": "italic", fill: "#888"});
          n.textContent = "no site: " + um.miss.join(", ");
          svg.appendChild(n);
        }
      });
    }
    // The search bars: the Explorer's (under the ligand row, shown while a ligand's volcanoes are click-pinned) and one
    // in each open row of the Compound tab. Each bar has its own input and list; all bars share the pins (volPins).
    var vsBar = document.getElementById("ifx-vsearch");
    function syncVolSearch() { if (vsBar) vsBar.classList.toggle("on", !!VPOS && volPinIdx !== null); }
    function renderVolChips() {
      document.querySelectorAll(".vs-chips").forEach(function(box) {
        box.innerHTML = "";
        volPins.forEach(function(g) {
          var ch = document.createElement("span"), x = document.createElement("span");
          ch.className = "vs-chip"; ch.textContent = g;
          x.className = "vs-x"; x.textContent = "×"; x.title = "remove"; x.setAttribute("data-g", g);
          ch.appendChild(x); box.appendChild(ch);
        });
        if (volPins.length > 1) {
          var cl = document.createElement("span");
          cl.className = "vs-clear"; cl.textContent = "clear";
          box.appendChild(cl);
        }
      });
    }
    function pinVolGene(g) {
      if (!g || !(g in vposIdx) || volPins.indexOf(g) !== -1) return;
      volPins.push(g);
      renderVolChips(); placeRings();
    }
    function wireVolSearch(bar) {
      var inp = bar.querySelector(".vs-in"), ac = bar.querySelector(".vs-ac"), items = [], active = -1;
      function show() {
        var q = (inp.value || "").trim().toUpperCase(), pre = [], mid = [];
        ac.innerHTML = ""; items = []; active = -1;
        if (!q) { ac.style.display = "none"; return; }
        for (var i = 0; i < VPOS.genes.length && pre.length < 12; i++) {   // genes that start with q first
          var at = VPOS.genes[i].toUpperCase().indexOf(q);
          if (at === 0) pre.push(VPOS.genes[i]); else if (at > 0 && mid.length < 12) mid.push(VPOS.genes[i]);
        }
        var m = pre.concat(mid).slice(0, 12);
        if (!m.length) { ac.innerHTML = '<div class="ac-empty">not measured in any volcano</div>'; ac.style.display = "block"; return; }
        m.forEach(function(g) {
          var d = document.createElement("div");
          d.className = "ac-item"; d.textContent = g;
          d.addEventListener("mousedown", function(e) { e.preventDefault(); pinVolGene(g); inp.value = ""; show(); });
          ac.appendChild(d); items.push(d);
        });
        ac.style.display = "block";
      }
      function pick() {
        var q = (inp.value || "").trim().toUpperCase();
        pinVolGene(active >= 0 ? items[active].textContent : (vposUp[q] || (items[0] && items[0].textContent)));
        inp.value = ""; show();
      }
      inp.addEventListener("input", show);
      inp.addEventListener("keydown", function(e) {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          active = e.key === "ArrowDown" ? Math.min(active + 1, items.length - 1) : Math.max(active - 1, 0);
          items.forEach(function(d, i) { d.className = "ac-item" + (i === active ? " active" : ""); });
        }
        else if (e.key === "Enter") { e.preventDefault(); pick(); }
        else if (e.key === "Escape") { inp.value = ""; show(); }
      });
      bar.querySelector(".vs-btn").addEventListener("click", function(e) { e.stopPropagation(); pick(); });
      bar.querySelector(".vs-chips").addEventListener("click", function(e) {
        var x = e.target.closest(".vs-x");
        if (x) volPins.splice(volPins.indexOf(x.getAttribute("data-g")), 1);
        else if (e.target.closest(".vs-clear")) volPins.length = 0;
        else return;
        renderVolChips(); placeRings();
      });
    }
    // A search bar for an open row of the Compound tab (the Explorer's bar is in the page markup).
    function vsearchHtml() {
      return '<div class="vsearch on"><div class="vs-wrap">'
           + '<input type="text" class="vs-in" placeholder="search a gene to show in the volcanoes…" autocomplete="off" spellcheck="false">'
           + '<button class="vs-btn" title="Show this gene in every volcano, like a hit">Pin</button><div class="vs-ac"></div></div>'
           + '<span class="vs-chips"></span></div>';
    }
    if (VPOS) {
      if (vsBar) wireVolSearch(vsBar);
      document.addEventListener("click", function(e) {   // a click outside a bar's input and list closes the list
        document.querySelectorAll(".vs-ac").forEach(function(ac) {
          if (e.target !== ac.parentNode.querySelector(".vs-in") && !ac.contains(e.target)) ac.style.display = "none";
        });
      });
    }
    // PNG of one volcano or ubiquitinomics plot as shown: a title, the image and its marks (3x the screen size).
    // A file:// page cannot export a canvas that holds a local image, so it opens the image instead.
    function volTitle(wrap) {
      var cell = wrap.closest(".vcell");
      if (cell) {
        var lab = cell.parentNode.previousElementSibling, sub = (cell.querySelector(".vlabel") || {}).textContent || "";
        return [(lab && lab.classList.contains("vstem-lab")) ? lab.textContent : (wrap.getAttribute("data-g") || currentGene),
                (wrap.classList.contains("uwrap") ? "Ubiquitinomics · " : "") + sub];
      }
      var prev = wrap.previousElementSibling;
      return [(prev && prev.classList.contains("vlabel")) ? prev.textContent : (wrap.getAttribute("data-g") || currentGene), ""];
    }
    function saveVolcanoPng(wrap) {
      var obj = wrap.querySelector("object.vobj"); if (!obj) return;
      var url = obj.getAttribute("data"), S = 1080, H = 90, k = S / 360, t = volTitle(wrap), img = new Image();
      img.onload = function() {
        var cv = document.createElement("canvas"), c = cv.getContext("2d");
        cv.width = S; cv.height = S + H;
        c.fillStyle = "#fff"; c.fillRect(0, 0, cv.width, cv.height);
        c.fillStyle = "#1D3557"; c.font = "600 30px sans-serif"; c.fillText(t[0], 14, 38, S - 28);
        c.fillStyle = "#555"; c.font = "26px sans-serif"; c.fillText(t[1], 14, 76, S - 28);
        c.drawImage(img, 0, H, S, S);
        var X = function(f) { return f * S; }, Y = function(f) { return H + f * S; };
        var fx = parseFloat(wrap.getAttribute("data-fx")), fy = parseFloat(wrap.getAttribute("data-fy"));
        var ring = !isNaN(fx) && !isNaN(fy), fg = wrap.getAttribute("data-g") || currentGene;
        if (ring) {
          var left = fx > 0.7, tx = X(fx) + (left ? -9 : 9) * k;
          c.strokeStyle = "#000"; c.lineWidth = 1.5 * k;
          c.beginPath(); c.arc(X(fx), Y(fy), 6 * k, 0, 2 * Math.PI); c.stroke();
          c.lineWidth = 0.7 * k;
          c.beginPath(); c.moveTo(X(fx), Y(fy)); c.lineTo(tx, Y(fy) - 6 * k); c.stroke();
          c.fillStyle = "#000"; c.font = "700 " + (11 * k) + "px sans-serif"; c.textAlign = left ? "end" : "start";
          c.fillText(fg, tx, Y(fy) - 8 * k);
        }
        var pm = volPinMarks(obj.getAttribute("data-vfn"));
        pm.marks.forEach(function(m) {
          var lft = m.fx > 0.7;
          c.fillStyle = m.col; c.beginPath(); c.arc(X(m.fx), Y(m.fy), 4 * k, 0, 2 * Math.PI); c.fill();
          c.strokeStyle = "#fff"; c.lineWidth = 0.8 * k; c.stroke();
          if (ring && m.g === fg) return;   // the focal gene keeps the ring's label only
          c.fillStyle = "#000"; c.font = "700 " + (10 * k) + "px sans-serif"; c.textAlign = lft ? "end" : "start";
          c.fillText(m.g, X(m.fx) + (lft ? -6 : 6) * k, Y(m.fy) - 5 * k);
        });
        if (pm.miss.length) {
          c.fillStyle = "#888"; c.font = "italic " + (10 * k) + "px sans-serif"; c.textAlign = "start";
          c.fillText("not measured: " + pm.miss.join(", "), X(VPOS.axrect[0]) + 4 * k, Y(1 - VPOS.axrect[3]) + 11 * k);
        }
        var um = wrap.classList.contains("uwrap") ? ubiMarks(wrap) : null;   // an ubiquitinomics plot: its sites, as placeUbi
        if (um) {
          um.marks.forEach(function(m) {
            var lft = m.fx > 0.7;
            c.fillStyle = m.col; c.beginPath(); c.arc(X(m.fx), Y(m.fy), 3.5 * k, 0, 2 * Math.PI); c.fill();
            c.strokeStyle = "#fff"; c.lineWidth = 0.8 * k; c.stroke();
            c.font = "700 " + (9 * k) + "px sans-serif"; c.textAlign = lft ? "end" : "start";
            c.fillText(m.s[0], X(m.fx) + (lft ? -5 : 5) * k, Y(m.fy) - 4 * k);
          });
          if (um.miss.length) {
            c.fillStyle = "#888"; c.font = "italic " + (10 * k) + "px sans-serif"; c.textAlign = "start";
            c.fillText("no site: " + um.miss.join(", "), X(UBI.axrect[0]) + 4 * k, Y(1 - UBI.axrect[3]) + 11 * k);
          }
        }
        var name = (t[0] + "_" + t[1]).replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 120) + ".png";
        try {
          cv.toBlob(function(b) { saveBlob(b, name, [{description: "PNG image", accept: {"image/png": [".png"]}}]); }, "image/png");
        } catch (err) { window.open(url, "_blank"); }
      };
      img.onerror = function() { window.open(url, "_blank"); };
      img.src = url;
    }
    [volBox, document.getElementById("cmp-view")].forEach(function(el) {
      if (el) el.addEventListener("click", function(e) {
        var b = e.target.closest(".vdl"); if (!b) return;
        e.stopPropagation();
        saveVolcanoPng(b.parentNode);
      });
    });
    // --- Compound tab (2026-11-12) ---
    // Rows: the tested targets of the validation reports (__COMPOUND_TABLE__.rows, listed first), then every
    // significant (down) pair of the panel data; one row per (Molecule-Batch ID, gene), the compound id where the
    // data has no batch id. A report column (CT.rep[j] >= 0, 2026-12-01) shows the validation report's code of the
    // row: Y tick, N cross, P hourglass, none empty. Plate bits: Primary = an experiment on a primary-screen plate
    // (any batch); another plate column = a validation plate with that suffix (same batch). Plates boxes (2026-11-12):
    // aP / aV = the activity bits of the batch's hits on primary / validation plates and of its tested-target experiments.
    var CT = window.__COMPOUND_TABLE__ || {cols: [], rep: [], rows: [], page: 100}, CT_NOLVL = 1 << 30;
    var CT_WAIT = '<span class="st-p" title="IN PROGRESS"><svg viewBox="0 0 16 16" width="14" height="14">'
      + '<path d="M2.5 1.5h11M2.5 14.5h11" stroke="#a67c00" stroke-width="1.6" stroke-linecap="round"/>'
      + '<path d="M3.6 2.3h8.8c0 3-3.3 4-3.3 5.7s3.3 2.7 3.3 5.7H3.6c0-3 3.3-4 3.3-5.7S3.6 5.3 3.6 2.3z" '
      + 'fill="#f6c343" stroke="#a67c00" stroke-width="1" stroke-linejoin="round"/></svg></span>';
    var cmpHead = document.querySelector("#cmp-table thead"), cmpBody = document.querySelector("#cmp-table tbody"),
        cmpSearch = document.getElementById("cmp-search"), cmpCount = document.getElementById("cmp-count"),
        cmpPage = document.getElementById("cmp-page"), cmpPrev = document.getElementById("cmp-prev"),
        cmpNext = document.getElementById("cmp-next"), cmpActs = document.getElementById("cmp-acts"),
        cmpPrim = document.getElementById("cmp-prim"), cmpVal = document.getElementById("cmp-val"),
        cmpDv = document.getElementById("cmp-dv"), cmpHot = document.getElementById("cmp-hot"),
        cmpScroll = document.getElementById("cmp-scroll"), cmpImg = document.getElementById("cmp-img"),
        cmpPl = document.getElementById("cmp-pl"), cmpPlN = document.getElementById("cmp-pln"),
        cmpAc = document.getElementById("cmp-ac"), cmpChips = document.getElementById("cmp-chips");
    if (!Object.keys(cmpDevalidatedSet).length)   // no devalidated compound in the page: no box
      document.querySelectorAll("#cmp-view .cmp-dv").forEach(function(el) { el.style.display = "none"; });
    var ctHotSet = {}, ctHotOn = false;   // the Targets toggle: the hot targets of the page; on = only their rows
    (window.__HOT_TARGETS__ || []).forEach(function(g) { ctHotSet[g] = 1; });
    if (!Object.keys(ctHotSet).length)   // no hot target in the page: no toggle
      document.querySelectorAll("#cmp-view .cmp-hot").forEach(function(el) { el.style.display = "none"; });
    var ctRows = null, ctOrderDef = null, ctKeys = {}, ctLast = null, ctSort = {k: null, dir: 1}, ctOpen = {}, ctCarry = "",
        ctDrawn = false, ctPage = 0, ctSpan = CT.cols.length + 5, ctSize = Math.max(1, CT.page || 100), ctTimer = null,
        ctThumb = {}, ctPlKey = "", ctChips = [], ctNames = null, ctPinPl = null, ctAcData = [], ctAcAct = -1,
        CT_KIND = {gene: "gene", mb: "batch", cmp: "compound", plate: "plate", date: "date"};
    var ctLevels = (window.__ACTIVITIES__ || []).slice(), ctLevelIdx = {}, ctTicked = {};
    ctLevels.forEach(function(a, i) { ctLevelIdx[a] = i; });
    function ctLevelBit(a) {   // the bit of an activity level (CT_NOLVL: no level); a level outside __ACTIVITIES__ gets the next bit
      if (!a) return CT_NOLVL;
      if (!(a in ctLevelIdx)) ctLevelIdx[a] = ctLevels.push(a) - 1;
      return 1 << ctLevelIdx[a];
    }
    function ctBuild() {
      var prim = -1, suf = {}, at = {};
      CT.cols.forEach(function(c, j) { var C = String(c).toUpperCase(); if (C === "PRIMARY") prim = j; else if (CT.rep[j] < 0) suf[C] = j; });
      ctRows = CT.rows.map(function(r) {
        return {mbid: r[0], gene: r[1], cmp: r[2], rv: r[3], nx: r[4], cm: r[5], t: null, st: 0, aP: 0, aV: 0, tgt: 1};
      });
      ctRows.forEach(function(r, i) { at[r.mbid + "|" + r.gene] = i; });
      var GC = Object.assign({"-": window.__SILENT__ || []}, GENE_COMPOUNDS);   // "-": the batches with no hit
      Object.keys(GC).forEach(function(g) {
        GC[g].forEach(function(t) {
          if (!t || t[0] === "__META__" || !isPaged(t)) return;
          if (t[1] && !ctThumb[t[0]]) ctThumb[t[0]] = t[1];
          var by = {}, pbit = 0;
          t[3].forEach(function(pl) {
            var k = pl[5] || t[0], b = by[k] || (by[k] = {st: 0, aP: 0, aV: 0, hit: 0}), sx = valSufOf(pl[0]),
                v = isValidationPlate(pl[0]);
            if (!v) { if (prim >= 0) pbit = 1 << prim; }
            else if (sx in suf) b.st |= 1 << suf[sx];
            if (!pl[6]) { b.hit = 1; if (v) b.aV |= ctLevelBit(pl[3]); else b.aP |= ctLevelBit(pl[3]); }
            else if (pl[11] && v) b.aV |= ctLevelBit(pl[3]);
          });
          Object.keys(by).forEach(function(k) {
            var b = by[k], i = at[k + "|" + g];
            if (i === undefined) {
              if (!b.hit) return;
              i = at[k + "|" + g] = ctRows.length;
              ctRows.push({mbid: k, gene: g, cmp: t[0], rv: "", nx: "", cm: "", t: null, st: 0, aP: 0, aV: 0, tgt: 0});
            }
            var r = ctRows[i];
            r.t = t; r.st |= b.st | pbit; r.aP |= b.aP; r.aV |= b.aV;
          });
        });
      });
      ctRows.forEach(function(r, i) {   // a tested target with no experiment in the page stays a validation row
        r.i = i; r.txt = (r.mbid + " " + r.gene).toUpperCase();
        if (r.tgt && !r.aV) r.aV = CT_NOLVL;
        r.vt = CT.cols.some(function(c, j) { return j !== prim && ctRank(r, j) === 0; }) ? 1 : 0;   // a tick in a validation column
        r.dv = cmpDevalidatedSet[r.cmp] ? 1 : 0;
        r.hot = ctHotSet[r.gene] ? 1 : 0;
      });
      var key = ctRows.map(function(r) { return r.mbid + "|" + r.gene; }), rest = [];
      for (var i = CT.rows.length; i < ctRows.length; i++) rest.push(i);
      rest.sort(function(x, y) { return key[x] < key[y] ? -1 : (key[x] > key[y] ? 1 : 0); });
      ctOrderDef = ctRows.slice(0, CT.rows.length).map(function(r) { return r.i; }).concat(rest);
      cmpHead.innerHTML = '<tr><th class="cmp-arw"></th><th data-k="mbid">Molecule-Batch ID</th><th data-k="gene" title="-: a batch with no hit in any experiment (tick Silent in Activity)">gene</th>'
        + CT.cols.map(function(c, j) {
            return '<th class="st" data-k="' + j + '" title="' + (CT.rep[j] < 0 ? 'from the plates' : 'from the validation report')
                 + '">' + rbEsc(c) + '</th>';
          }).join('')
        + '<th data-k="nx">Next step</th><th data-k="cm">Comment</th></tr>';
      var def = window.__ACTIVITY_DEFAULTS__;   // the Activity and devalidated boxes start as in the Explorer
      ctLevels.forEach(function(a) { ctTicked[a] = !def || def.indexOf(a) >= 0; });
      ctTicked[""] = window.__ACTIVITY_NO_LEVEL__ !== false;   // the no-level box (config ACTIVITY_NO_LEVEL)
      cmpDv.checked = !cmpValDefaults || cmpValDefaults.indexOf(cmpValLabelNo) >= 0;
      cmpActs.innerHTML = ctLevels.concat("").map(function(a) {
        return '<label' + (a ? '' : ' title="a hit that has no activity in its report, or a tested target that has no experiment in the page"')
          + '><input type="checkbox" value="' + rbEsc(a) + '"' + (ctTicked[a] ? ' checked' : '') + '>' + (a ? rbEsc(a) : 'no level') + '</label>';
      }).join('');
    }
    function ctTextOrder(k) {   // the row indexes in the natural order of column k, then of the other text column (cached)
      if (ctKeys[k]) return ctKeys[k];
      var pad = function(s) { return String(s).toUpperCase().replace(/[0-9]+/g, function(m) { return ("0000000000" + m).slice(-10); }); };
      var key = ctRows.map(function(r) { return (r[k] === "" || r[k] === "-" ? "\\uffff" : pad(r[k])) + "|" + pad(k === "mbid" ? r.gene : r.mbid); });
      var o = ctRows.map(function(r) { return r.i; });
      o.sort(function(x, y) { return key[x] < key[y] ? -1 : (key[x] > key[y] ? 1 : x - y); });
      return (ctKeys[k] = o);
    }
    function ctPlateHit(r, mP, mV, set) {   // a hit (or tested-target experiment) of the row's batch on a plate of set, of a ticked kind and level
      var L = r.t ? r.t[3] : [];
      for (var j = 0; j < L.length; j++) {
        var pl = L[j], v;
        if (!set[pl[0]] || (pl[5] || r.t[0]) !== r.mbid) continue;
        v = isValidationPlate(pl[0]);
        if ((!pl[6] || (pl[11] && v)) && (ctLevelBit(pl[3]) & (v ? mV : mP))) return true;
      }
      return false;
    }
    function ctPlateKey() {   // the Explorer plates of the box ("" when it is off); the label shows their count
      var on = Object.keys(ticked).filter(function(p) { return ticked[p]; });
      cmpPlN.textContent = " (" + on.length + ")";
      return cmpPl.checked ? on.join("|") : "";
    }
    function ctDatePlates(d) {   // the plates of a date block (no validation plate)
      var D = window.__PLATE_DATES__ || {};
      return Object.keys(ticked).filter(function(p) { return D[p] === d && !isValidationPlate(p); });
    }
    function ctNameList() {   // the names to pin: genes, batches, compounds, plates and plate dates (built once)
      if (ctNames) return ctNames;
      var seen = {}, D = window.__PLATE_DATES__ || {}, out = [];
      var add = function(t, v) { if (v && !seen[t + ":" + v]) { seen[t + ":" + v] = 1; out.push({t: t, v: v, u: v.toUpperCase()}); } };
      ctRows.forEach(function(r) { add("gene", r.gene); add("mb", r.mbid); });
      ctRows.forEach(function(r) { if (!seen["mb:" + r.cmp]) add("cmp", r.cmp); });
      Object.keys(ticked).forEach(function(p) { add("plate", p); });
      Object.keys(D).forEach(function(p) { if (!isValidationPlate(p)) add("date", D[p]); });
      return (ctNames = out);
    }
    function ctKey(x, q) { return x.t === "date" ? [x.u.replace(/-/g, ""), q.replace(/-/g, "")] : [x.u, q]; }   // a date also as YYYYMMDD
    function ctSuggest(q) {   // up to 12 names that hold q: the exact name, then the names that start with q, then the rest
      var Q = q.trim().toUpperCase(), hit = [[], [], []];
      if (!Q || !ctRows) return [];
      ctNameList().forEach(function(x) {
        var k = ctKey(x, Q), i = k[1] ? k[0].indexOf(k[1]) : -1;
        if (i >= 0) hit[k[0] === k[1] ? 0 : i === 0 ? 1 : 2].push(x);
      });
      return hit[0].concat(hit[1], hit[2]).slice(0, 12);
    }
    function ctExact(q) {   // the name that q names exactly, in any case
      var Q = q.trim().toUpperCase();
      return ctNameList().filter(function(x) { var k = ctKey(x, Q); return k[0] === k[1]; })[0] || null;
    }
    function ctChipsDraw() {   // the chip line under the search: Pinned (n), clear, one chip per pinned name
      cmpChips.style.display = ctChips.length ? "block" : "none";
      cmpChips.innerHTML = !ctChips.length ? "" : '<span class="pin-hd">Pinned (' + ctChips.length + ') <span class="cmp-clr">clear</span></span>'
        + ctChips.map(function(c, i) {
            var tag = c.t === "gene" ? "" : ' <span class="pin-n">' + (c.t === "date" ? "date, " + ctDatePlates(c.v).length + " plates" : CT_KIND[c.t]) + '</span>';
            return '<span class="pin-chip' + ({mb: " pin-cmp", cmp: " pin-cmp", plate: " pin-pl", date: " pin-pl"}[c.t] || "") + '">'
                 + rbEsc(c.v) + tag + '<span class="pin-x" data-i="' + i + '">&times;</span></span>';
          }).join("");
    }
    function ctPin(xs) {   // pin names as chips (a name pinned before stays once), then filter again
      xs.forEach(function(x) { if (!ctChips.some(function(c) { return c.t === x.t && c.v === x.v; })) ctChips.push({t: x.t, v: x.v}); });
      clearTimeout(ctTimer); ctChipsDraw(); ctRender();
    }
    function ctChipSets() {   // the chips by kind; pl = the pinned plates (a date gives its plates), null without one
      var s = {n: ctChips.length, gene: {}, mb: {}, cmp: {}, pl: null};
      ctChips.forEach(function(c) {
        if (c.t !== "plate" && c.t !== "date") { s[c.t][c.v] = 1; return; }
        s.pl = s.pl || {};
        (c.t === "date" ? ctDatePlates(c.v) : [c.v]).forEach(function(p) { s.pl[p] = 1; });
      });
      return s;
    }
    function ctVisible() {   // the rows that pass the boxes, match a chip and hold every search word, in the sort order
      var words = (cmpSearch.value || "").toUpperCase().split(/[ ,;]+/).filter(Boolean), tick = 0, out = [], hidden = 0;
      Object.keys(ctTicked).forEach(function(a) { if (ctTicked[a]) tick |= ctLevelBit(a); });
      var k = ctSort.k, txt = ["mbid", "gene", "nx", "cm"].indexOf(k) >= 0, order = txt ? ctTextOrder(k) : ctOrderDef;
      var mP = cmpPrim.checked ? tick : 0, mV = cmpVal.checked ? tick : 0, wD = cmpDv.checked, wPl = cmpPl.checked, cs = ctChipSets();
      ctPinPl = cs.pl;
      for (var n = 0; n < order.length; n++) {
        var r = ctRows[txt && ctSort.dir < 0 ? order[order.length - 1 - n] : order[n]], ok = true;
        for (var w = 0; w < words.length && ok; w++) ok = r.txt.indexOf(words[w]) >= 0;
        if (!ok) continue;
        var mv = r.vt || r.gene === "-" ? mV : 0;   // the validation box keeps only a row with a tick in a validation column, or a "-" row
        r.pv = !!(cs.pl && ctPlateHit(r, mP, mv, cs.pl));   // the batch has a hit on a pinned plate
        if (cs.n && !(r.pv || cs.gene[r.gene] || cs.mb[r.mbid] || cs.cmp[r.cmp])) continue;
        if ((wPl ? ctPlateHit(r, mP, mv, ticked) : (r.aP & mP) || (r.aV & mv)) && (wD || !r.dv) && (!ctHotOn || r.hot)) out.push(r);
        else hidden++;
      }
      if (k !== null && !txt) {   // a status column: ticks, hourglasses, crosses, empty cells (a second click: reversed)
        var g = [[], [], [], []];
        out.forEach(function(r) { g[ctRank(r, +k)].push(r); });
        if (ctSort.dir < 0) g.reverse();
        out = [].concat.apply([], g);
      }
      return {rows: out, hidden: hidden};
    }
    function ctRank(r, j) {   // the sort group of a status cell: 0 tick, 1 hourglass, 2 cross, 3 empty
      if (CT.rep[j] < 0) return r.st & (1 << j) ? 0 : 2;
      var x = {Y: 0, P: 1, N: 2}[r.rv.charAt(CT.rep[j])];
      return x === undefined ? 3 : x;
    }
    function ctCell(r, j) {   // a status cell: the report code of the row, or the plate bit
      if (CT.rep[j] < 0) return r.st & (1 << j) ? '<span class="st-y" title="present">&#10003;</span>'
                                                 : '<span class="st-n" title="not present">&#10007;</span>';
      return {Y: '<span class="st-y" title="YES">&#10003;</span>', N: '<span class="st-n" title="NO">&#10007;</span>',
              P: CT_WAIT}[r.rv.charAt(CT.rep[j])] || '';
    }
    function ubiHtml(r) {   // the Ubiquitinomics section of an open row: the plots of the row's batch, shortest time first ("" if none)
      var ix = UBI ? UBI.bat[r.mbid] || [] : [];
      if (!ix.length) return "";
      var h = '<div class="vsec">Ubiquitinomics</div><div class="ulegend"><span class="udot" style="background:' + UBI.up
            + '"></span>significant up' + (r.gene === "-" ? '' : '<span class="udot" style="background:' + UCOL_ROW
            + '"></span>sites of ' + rbEsc(r.gene)) + '</div><div class="ustem">';
      ix.forEach(function(i) {
        var e = UBI.exp[i];
        h += '<div class="vcell"><div class="vlabel">' + rbEsc(e[1]) + '</div><div class="uwrap" data-g="' + rbEsc(r.gene) + '">'
           + '<object class="vobj" type="image/svg+xml" data="' + UBI.base + '/' + e[0] + '" data-ufn="' + e[0] + '"></object>'
           + '<span class="vdl" title="Save this plot as PNG">' + VDL_ICON + '</span></div></div>';
      });
      return h + '</div>';
    }
    function ctDetailHtml(r) {   // the volcanoes of the ticked plate kinds ("validation" also the primary ones; Explorer / pinned plates); the ubiquitinomics plots under them
      var wP = cmpPrim.checked, wV = cmpVal.checked, wPl = cmpPl.checked;
      var vps = r.t ? r.t[3].filter(function(pl) { return (isValidationPlate(pl[0]) ? wV : wP || wV) && (!wPl || ticked[pl[0]]); }) : [];
      var vpin = r.pv ? vps.filter(function(pl) { return ctPinPl[pl[0]]; }) : [];
      if (vpin.length) vps = vpin;   // a row that matched through a pinned plate: only those plates
      var v = vps.length ? volcanoHtml(r.t, vps, r.gene, r.cmp) : "", u = ubiHtml(r);
      return '<tr class="cmp-detail" data-i="' + r.i + '"><td colspan="' + ctSpan + '">'
           + ((v || u) && VPOS ? vsearchHtml() : '')
           + (u ? '<div class="vsec">Proteomics</div>' : '')
           + (v ? '<div class="volcano">' + v + '</div>'
                : '<div class="cmp-none">no volcano of this compound for this gene on the ticked plates</div>')
           + (u ? '<div class="volcano">' + u + '</div>' : '')
           + '</td></tr>';
    }
    function ctImgHtml(c) {   // the structure image of compound c, as in the Explorer cells
      var v = ctThumb[c];
      if (!v) return '<div class="noimg">(no structure)</div>';
      return '<img src="' + ((window.__THUMB_MODE__ || "b64") === "path" ? (window.__THUMB_DIR__ || "srb_png") + '/' + v + '.png'
                                                                         : 'data:image/png;base64,' + v) + '" draggable="false"/>';
    }
    function ctWireDetail(tr) {
      var bar = tr.querySelector(".vsearch");
      if (bar) { wireVolSearch(bar); renderVolChips(); }
      wireVolcanoes(tr);
    }
    function ctRender(keepPage) {   // keepPage: a page change only (the same rows)
      if (!keepPage || !ctLast) { ctLast = ctVisible(); ctPage = 0; ctPlKey = ctPlateKey(); }
      var rows = ctLast.rows, pages = Math.max(1, Math.ceil(rows.length / ctSize)), html = "";
      ctPage = Math.min(Math.max(0, ctPage), pages - 1);
      rows.slice(ctPage * ctSize, (ctPage + 1) * ctSize).forEach(function(r) {
        html += '<tr class="cmp-row' + (ctOpen[r.i] ? ' open' : '') + '" data-i="' + r.i + '">'
              + '<td class="cmp-arw" title="show the volcanoes"><span class="fp-caret">&#9662;</span></td>'
              + '<td class="cmp-mb">' + rbEsc(r.mbid) + '</td><td>' + rbEsc(r.gene) + '</td>'
              + CT.cols.map(function(c, j) { return '<td class="st">' + ctCell(r, j) + '</td>'; }).join('')
              + '<td class="cmt">' + rbEsc(r.nx) + '</td><td class="cmt">' + rbEsc(r.cm) + '</td></tr>'
              + (ctOpen[r.i] ? ctDetailHtml(r) : '');
      });
      cmpBody.innerHTML = html || '<tr><td colspan="' + ctSpan + '" class="cmp-none">'
        + (ctRows.length ? 'no row passes the search and the filters' : 'no rows in this build') + '</td></tr>';
      cmpCount.textContent = rows.length.toLocaleString() + ' rows'
        + (ctLast.hidden ? ' · ' + ctLast.hidden.toLocaleString() + ' hidden by the filters' : '');
      cmpPage.textContent = 'page ' + (ctPage + 1).toLocaleString() + ' / ' + pages.toLocaleString();
      cmpPrev.classList.toggle("disabled", ctPage === 0);
      cmpNext.classList.toggle("disabled", ctPage >= pages - 1);
      cmpHead.querySelectorAll("th[data-k]").forEach(function(th) {
        var old = th.querySelector(".srt"); if (old) old.remove();
        if (th.getAttribute("data-k") === String(ctSort.k))
          th.insertAdjacentHTML("beforeend", '<span class="srt">' + (ctSort.dir > 0 ? '&#9650;' : '&#9660;') + '</span>');
      });
      cmpScroll.scrollTop = 0;
      cmpImg.style.display = "none";
      cmpBody.querySelectorAll("tr.cmp-detail").forEach(ctWireDetail);
      ctDrawn = true;
    }
    function ctToggle(tr) {
      var i = +tr.getAttribute("data-i"), next = tr.nextElementSibling;
      if (ctOpen[i]) {
        delete ctOpen[i]; tr.classList.remove("open");
        if (next && next.classList.contains("cmp-detail")) next.remove();
      } else {
        ctOpen[i] = 1; tr.classList.add("open");
        tr.insertAdjacentHTML("afterend", ctDetailHtml(ctRows[i]));
        ctWireDetail(tr.nextElementSibling);
      }
    }
    cmpHead.addEventListener("click", function(e) {
      var th = e.target.closest("th[data-k]"); if (!th) return;
      var k = th.getAttribute("data-k");
      ctSort = {k: k, dir: ctSort.k === k ? -ctSort.dir : 1};
      ctRender();
    });
    cmpBody.addEventListener("click", function(e) {
      var a = e.target.closest("td.cmp-arw"); if (a) ctToggle(a.parentNode);
    });
    cmpBody.addEventListener("mouseover", function(e) {   // the structure image next to the Molecule-Batch ID
      var td = e.target.closest("td.cmp-mb"); if (!td) return;
      var b = td.getBoundingClientRect();
      cmpImg.innerHTML = ctImgHtml(ctRows[+td.parentNode.getAttribute("data-i")].cmp);
      cmpImg.style.left = (b.right + 8) + "px";
      cmpImg.style.top = Math.max(4, Math.min(b.top - 4, window.innerHeight - 260)) + "px";
      cmpImg.style.display = "block";
    });
    cmpBody.addEventListener("mouseout", function(e) {
      var td = e.target.closest("td.cmp-mb");
      if (td && !td.contains(e.relatedTarget)) cmpImg.style.display = "none";
    });
    cmpScroll.addEventListener("scroll", function() { cmpImg.style.display = "none"; });
    function ctAcDraw() {   // the suggestions under the search
      var q = (cmpSearch.value || "").trim();
      ctAcData = ctSuggest(q); ctAcAct = -1;
      cmpAc.style.display = q ? "block" : "none";
      cmpAc.innerHTML = !q ? "" : !ctAcData.length ? '<div class="ac-empty">no name to pin; the text filters the rows</div>'
        : ctAcData.map(function(x, i) {
            return '<div class="ac-item" data-i="' + i + '">' + rbEsc(x.v) + (x.t === "gene" ? "" : ' <span class="ac-tag">' + CT_KIND[x.t] + '</span>') + '</div>';
          }).join("");
    }
    cmpSearch.addEventListener("input", function() { ctAcDraw(); clearTimeout(ctTimer); ctTimer = setTimeout(function() { ctRender(); }, 150); });
    cmpSearch.addEventListener("keydown", function(e) {   // arrows choose a suggestion, Enter pins it, Escape clears the text
      var items = cmpAc.querySelectorAll(".ac-item");
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        ctAcAct = Math.max(0, Math.min(items.length - 1, ctAcAct + (e.key === "ArrowDown" ? 1 : -1)));
        items.forEach(function(d, i) { d.classList.toggle("active", i === ctAcAct); });
      } else if (e.key === "Enter") {
        var x = ctAcData[ctAcAct] || ctExact(cmpSearch.value) || ctAcData[0];
        if (x) { e.preventDefault(); cmpSearch.value = ""; ctAcDraw(); ctPin([x]); }
      } else if (e.key === "Escape") { cmpSearch.value = ""; ctAcDraw(); ctRender(); }
    });
    cmpAc.addEventListener("mousedown", function(e) {
      var d = e.target.closest(".ac-item"); if (!d) return;
      e.preventDefault();
      var x = ctAcData[+d.getAttribute("data-i")]; cmpSearch.value = ""; ctAcDraw(); ctPin([x]);
    });
    document.addEventListener("click", function(e) { if (e.target !== cmpSearch && !cmpAc.contains(e.target)) cmpAc.style.display = "none"; });
    cmpSearch.addEventListener("paste", function(e) {   // a pasted list pins every name that it names (exact name, any case)
      var t = e.clipboardData.getData("text").trim(), got = {}, miss = [];
      if (!/[^\\w.\\-]/.test(t) || !ctRows) return;   // one name: the suggestions, as typed
      e.preventDefault();
      t.split(/[^\\w.\\-]+/).filter(Boolean).forEach(function(q) {
        var x = ctExact(q);
        if (x) got[x.t + ":" + x.v] = x; else if (miss.indexOf(q) < 0) miss.push(q);
      });
      var xs = Object.keys(got).map(function(k) { return got[k]; });
      if (xs.length) ctPin(xs);
      cmpAc.innerHTML = '<div class="ac-empty">' + xs.length + ' of ' + (xs.length + miss.length) + ' pinned'
                      + (miss.length ? ' · not found: ' + rbEsc(miss.join(", ")) : '') + '</div>';
      cmpAc.style.display = "block";
    });
    cmpChips.addEventListener("click", function(e) {
      if (e.target.classList.contains("cmp-clr")) ctChips = [];
      else if (e.target.classList.contains("pin-x")) ctChips.splice(+e.target.getAttribute("data-i"), 1);
      else return;
      ctChipsDraw(); ctRender();
    });
    cmpActs.addEventListener("change", function(e) {
      if (e.target.type !== "checkbox") return;
      ctTicked[e.target.value] = e.target.checked; ctRender();
    });
    document.querySelector("#cmp-view .cmp-an").addEventListener("click", function(e) {
      var a = e.target.getAttribute("data-a"); if (!a) return;
      Object.keys(ctTicked).forEach(function(l) { ctTicked[l] = a === "all"; });
      cmpActs.querySelectorAll("input").forEach(function(b) { b.checked = a === "all"; });
      ctRender();
    });
    [cmpPrim, cmpVal, cmpDv, cmpPl].forEach(function(b) { b.addEventListener("change", function() { ctRender(); }); });
    cmpHot.addEventListener("click", function(e) {   // a click on a segment picks it; a click on the border flips
      var seg = e.target.closest(".seg");
      ctHotOn = seg ? seg.getAttribute("data-hot") === "1" : !ctHotOn;
      cmpHot.querySelectorAll(".seg").forEach(function(s) { s.classList.toggle("active", (s.getAttribute("data-hot") === "1") === ctHotOn); });
      cmpHot.setAttribute("aria-checked", ctHotOn ? "true" : "false");
      ctRender();
    });
    cmpPrev.addEventListener("click", function() { if (ctPage > 0) { ctPage--; ctRender(true); } });
    cmpNext.addEventListener("click", function() { ctPage++; ctRender(true); });
    // Tabs: the Compound view covers the Explorer, which keeps its state. A compound click-pinned in the Explorer
    // opens in the Compound tab: the search holds its id and the pinned gene, and its rows for that gene open.
    var tabEls = document.querySelectorAll("#ifx-tabs .tab");
    function showTab(name) {
      var cmp = name === "compound";
      document.body.classList.toggle("tab-cmp", cmp);
      tabEls.forEach(function(el) { el.classList.toggle("on", el.getAttribute("data-tab") === name); });
      if (!cmp) return;
      if (ctRows) ctShow();
      else { cmpCount.textContent = "building the table…"; setTimeout(ctShow, 30); }   // paint the tab first
    }
    function ctShow() {
      if (!ctRows) ctBuild();
      var t = volPinIdx !== null && fullArr ? fullArr[volPinIdx] : null, key = t ? t[0] + "|" + currentGene : "";
      if (key && key !== ctCarry) {
        ctCarry = key; cmpSearch.value = t[0] + " " + currentGene; ctOpen = {}; ctChips = []; ctChipsDraw();
        ctRows.forEach(function(r) { if (r.cmp === t[0] && r.gene === currentGene) ctOpen[r.i] = 1; });
        ctRender();
      }
      else if (!ctDrawn) ctRender();
      else if (ctPlateKey() !== ctPlKey) ctRender();   // the box or its Explorer plates changed since the last render
      else { placeRings(); refreshStems(); }   // the open rows were hidden: place their rings and hover points again
    }
    tabEls.forEach(function(el) { el.addEventListener("click", function() { showTab(el.getAttribute("data-tab")); }); });
    function tabFromHash() {   // #Tab=Compound (alone or with the other link keys) opens that tab
      var m = /(?:^#|&)tab=([a-z]+)/i.exec(location.hash || "");
      if (m) showTab(m[1].toLowerCase() === "compound" ? "compound" : "explorer");
    }
    tabFromHash();
    window.addEventListener("hashchange", tabFromHash);
    window.addEventListener("resize", function() {
      document.querySelectorAll(".vstem").forEach(function(vstem) { clearTrace(vstem); placeHotspots(vstem); });
      placeRings();
    });
    function markVolPin(cell) {
      var prev = row.querySelector(".cell.vpin");
      if (prev) prev.classList.remove("vpin");
      if (cell) cell.classList.add("vpin");
    }
    // Hover = peek (only while no volcano is click-pinned). Click = pin/toggle so
    // you can scroll the stacked volcanoes without them vanishing.
    row.addEventListener("mouseover", function(e) {
      if (!pinned || volPinIdx !== null) return;
      var cell = e.target.closest(".cell");
      if (cell) showVolcano(cell);
    });
    // The peek closes only when the pointer leaves the whole panel, so it can move into the volcanoes
    // (below the row) and back to another compound (2026-10-23).
    box.addEventListener("mouseleave", function() {
      if (!pinned || volPinIdx !== null) return;
      volBox.style.display = "none";
    });
    row.addEventListener("click", function(e) {
      var cell = e.target.closest(".cell");
      if (!cell) return;
      if (clickMode) {                // click-to-select: a compound row toggles that compound's pin/hide
        e.stopPropagation();
        var _c = cell.getAttribute("data-cmp"), _m = clickMode;
        setTimeout(function() { _m === "hide" ? toggleHideCompound(_c) : togglePinCompound(_c); }, 0);
        return;
      }
      if (!pinned) return;
      e.stopPropagation();
      var idx = parseInt(cell.getAttribute("data-eidx"), 10);
      if (volPinIdx === idx) {        // click the same compound -> unpin
        volPinIdx = null;
        markVolPin(null);
        volBox.style.display = "none";
      } else {                        // pin this compound's volcano(s)
        volPinIdx = idx;
        markVolPin(cell);
        showVolcano(cell);
      }
      syncVolSearch();                // the volcano gene search shows while a ligand is pinned
    });
    gd.on("plotly_hover", function(e) {
      if (pinned) return;
      // Hover only opens the compound panel — volcanoes appear once a gene is CLICKED (pinned)
      // and then you hover a compound row (see the row "mouseover" handler above).
      box.style.display = render(e.points && e.points[0]) ? "block" : "none";
    });
    gd.on("plotly_unhover", function() {
      if (pinned) return;
      box.style.display = "none";
      if (researchBox) researchBox.style.display = "none";
    });
    gd.on("plotly_click", function(e) {
      var _p = e.points && e.points[0];
      if (clickMode && _p) {      // click-to-select: a dot toggles its gene pin/hide
        var _g = (_p.data && _p.data.text && _p.data.text[_p.pointNumber]) || _p.customdata || "";
        var _m = clickMode;       // defer out of Plotly's click dispatch — redraw() re-entrant here hangs
        if (_g) { setTimeout(function() { _m === "hide" ? toggleHideGene(_g) : togglePinGene(_g); }, 0); return; }
      }
      if (render(_p)) {
        pinned = true;
        clickedGene = currentGene;   // mark the clicked gene -> green ring
        box.classList.add("pinned");
        box.style.display = "block";
        if (researchBox) researchBox.classList.add("pinned");
        setTimeout(recolor3d, 0);    // repaint the green ring (deferred: redraw is re-entrant inside plotly_click)
      }
    });
    clo.addEventListener("click", unpin);
    document.addEventListener("keydown", function(e) {
      if (!pinned || (e.target && e.target.tagName === "INPUT") || document.body.classList.contains("tab-cmp")) return;   // typing, or the Compound tab
      if (e.key === "Escape") unpin();
      else if (e.key === "ArrowLeft")  goPage(-1);
      else if (e.key === "ArrowRight") goPage(1);
    });

    // --- checkbox panels (plates + activity) ---
    // One generic group; both filter the same way (Option B): a plate-row is
    // shown only if its plate AND its activity are ticked, and a compound is
    // listed only if it has a visible plate-row.
    function buildGroup(items, tickedMap, boxesEl, allId, noneId, onChange) {
      if (!items.length) {
        if (boxesEl.parentNode) boxesEl.parentNode.style.display = "none";
        return false;
      }
      var html = "";
      items.forEach(function(v) {
        html += '<label><input type="checkbox" value="' + v + '"'
              + (tickedMap[v] ? ' checked' : '') + '>' + v + '</label>';
      });
      boxesEl.innerHTML = html;
      boxesEl.addEventListener("change", function(e) {
        if (!e.target || e.target.type !== "checkbox") return;
        tickedMap[e.target.value] = e.target.checked;
        page = 0;
        if (onChange) onChange();  // e.g. sync V-mode legend keys to the ticks BEFORE the redraw
        recolor3d();              // re-colour genes (a gene greys out if it has no
        if (pinned) renderPage(); // compound on the ticked plates/activities)
      });
      function setAll(v) {
        items.forEach(function(it) { tickedMap[it] = v; });
        var cbs = boxesEl.querySelectorAll("input");
        for (var i = 0; i < cbs.length; i++) cbs[i].checked = v;
        page = 0;
        if (onChange) onChange();
        recolor3d();
        if (pinned) renderPage();
      }
      document.getElementById(allId).addEventListener("click", function(e) { e.stopPropagation(); setAll(true); });
      document.getElementById(noneId).addEventListener("click", function(e) { e.stopPropagation(); setAll(false); });
      return true;
    }
    // Plates grouped into collapsible per-date sub-blocks (a "nested dropdown" by
    // date) when __PLATE_DATES__ is supplied; otherwise the plain flat list. Each
    // date carries a tri-state parent checkbox toggling all its plates at once.
    function buildPlateGroup(items, dates, tickedMap, boxesEl, allId, noneId) {
      if (!items.length) { if (boxesEl.parentNode) boxesEl.parentNode.style.display = "none"; return false; }
      if (!dates || !Object.keys(dates).length)
        return buildGroup(items, tickedMap, boxesEl, allId, noneId);  // flat fallback
      // Validation plates are pulled out of their date groups into one validation block.
      var valItems = items.filter(isValidationPlate);
      var byDate = {}, order = [];
      items.filter(function(p) { return !isValidationPlate(p); }).forEach(function(p) {
        var d = dates[p] || "(no date)";
        if (!byDate[d]) { byDate[d] = []; order.push(d); }
        byDate[d].push(p);
      });
      function dateOrder(a, b) {                        // real dates ascending, "(no date)" last
        if (a === "(no date)") return 1;
        if (b === "(no date)") return -1;
        return a < b ? -1 : (a > b ? 1 : 0);
      }
      order.sort(dateOrder);
      boxesEl.classList.remove("pf-2col");              // each date sub-block owns its 2-col grid
      function dateBlock(label, list, n, cls) {
        var h = '<div class="pf-date collapsed' + (cls ? ' ' + cls : '') + '"><div class="pf-date-head">'
              + '<span class="fp-caret">&#9662;</span>'
              + '<input type="checkbox" class="pf-date-all">' + label
              + ' <span class="pf-date-n">(' + n + ')</span></div>'
              + '<div class="pf-date-boxes pf-2col">';
        list.forEach(function(p) {
          h += '<label><input type="checkbox" value="' + p + '"'
             + (tickedMap[p] ? ' checked' : '') + '>' + p + '</label>';
        });
        return h + '</div></div>';
      }
      // The validation block: ONE checkbox per plate stem (name minus the WT/MLN/KO suffix).
      // Ticking a stem toggles all its member plates (its data-plates, ordered WT, MLN, KO). The
      // per-condition side-by-side view lives in the volcano panel, not here.
      function validationBlock(groups) {   // groups = [{stem, plates:[ordered]}, ...]
        var rows = "", n = 0;
        groups.forEach(function(g) {
          n += g.plates.length;
          var allOn = g.plates.every(function(p) { return tickedMap[p]; });
          var conds = g.plates.map(valSufOf).filter(Boolean).join("/");
          rows += '<label class="pf-stem-row" title="' + g.plates.join(", ") + '">'
                + '<span class="pf-stem-name">' + g.stem + '</span>'
                + (conds ? ' <span class="pf-stem-cond">' + conds + '</span>' : '')
                + '<input type="checkbox" class="pf-stem" data-plates="' + g.plates.join(",") + '"'
                + (allOn ? ' checked' : '') + '></label>';
        });
        return '<div class="pf-date pf-validation collapsed"><div class="pf-date-head">'
             + '<span class="fp-caret">&#9662;</span>'
             + '<input type="checkbox" class="pf-date-all">validation'
             + ' <span class="pf-date-n">(' + n + ')</span></div>'
             + '<div class="pf-date-boxes pf-val-boxes">' + rows + '</div></div>';
      }
      // ONE validation block at the TOP, no dates (2026-11-04; plates unticked unless plate_defaults
      // lists them), set off from the dated plates by a separator (see .pf-validation CSS).
      var valGroups = validationGroups(valItems);
      var html = valGroups.length ? validationBlock(valGroups) : "";
      order.forEach(function(d) { html += dateBlock(d, byDate[d], byDate[d].length); });
      boxesEl.innerHTML = html;
      // A checkbox maps to one or more plates: a normal box → its own value; a validation
      // stem box (.pf-stem) → all its member plates (data-plates).
      function platesOf(inp) {
        if (inp.classList.contains("pf-stem"))
          return (inp.getAttribute("data-plates") || "").split(",").filter(Boolean);
        return inp.value ? [inp.value] : [];
      }
      // Re-derive each validation stem box's checked/indeterminate from its members' ticked state.
      function syncStems() {
        var stems = boxesEl.querySelectorAll(".pf-stem");
        for (var i = 0; i < stems.length; i++) {
          var ps = platesOf(stems[i]), on = 0;
          ps.forEach(function(p) { if (tickedMap[p]) on++; });
          stems[i].checked = ps.length > 0 && on === ps.length;
          stems[i].indeterminate = on > 0 && on < ps.length;
        }
      }
      function syncParent(dateEl) {
        var cbs = dateEl.querySelectorAll(".pf-date-boxes input"), on = 0;
        for (var i = 0; i < cbs.length; i++) if (cbs[i].checked) on++;
        var par = dateEl.querySelector(".pf-date-all");
        par.checked = on === cbs.length;
        par.indeterminate = on > 0 && on < cbs.length;
      }
      syncPlateUIHook = function() { syncStems(); var b = boxesEl.querySelectorAll(".pf-date"); for (var i = 0; i < b.length; i++) syncParent(b[i]); };
      syncStems();
      var blocks = boxesEl.querySelectorAll(".pf-date");
      for (var i = 0; i < blocks.length; i++) syncParent(blocks[i]);
      boxesEl.addEventListener("change", function(e) {
        var t = e.target; if (!t || t.type !== "checkbox") return;
        if (t.classList.contains("pf-date-all")) {      // parent toggles every box in its block
          var box = t.closest(".pf-date").querySelectorAll(".pf-date-boxes input");
          for (var j = 0; j < box.length; j++) {
            box[j].checked = t.checked; box[j].indeterminate = false;
            platesOf(box[j]).forEach(function(p) { tickedMap[p] = t.checked; });
          }
          t.indeterminate = false;
        } else {
          platesOf(t).forEach(function(p) { tickedMap[p] = t.checked; });
          t.indeterminate = false;
          syncParent(t.closest(".pf-date"));
        }
        page = 0; recolor3d(); if (pinned) renderPage();
      });
      boxesEl.addEventListener("click", function(e) {   // caret/header collapses the date's plate list
        if (e.target.type === "checkbox") return;       // let the parent checkbox toggle instead
        var head = e.target.closest(".pf-date-head");
        if (head) head.parentNode.classList.toggle("collapsed");
      });
      function setAll(v) {
        items.forEach(function(it) { tickedMap[it] = v; });
        var cbs = boxesEl.querySelectorAll("input[type=checkbox]");
        for (var i = 0; i < cbs.length; i++) { cbs[i].checked = v; cbs[i].indeterminate = false; }
        page = 0; recolor3d(); if (pinned) renderPage();
      }
      document.getElementById(allId).addEventListener("click", function(e) { e.stopPropagation(); setAll(true); });
      document.getElementById(noneId).addEventListener("click", function(e) { e.stopPropagation(); setAll(false); });
      return true;
    }
    var hasPlateG = buildPlateGroup(plates, window.__PLATE_DATES__ || null, ticked, pfBoxes, "pf-all", "pf-none");
    var hasActG   = buildGroup(activities, tickedAct, afBoxes, "af-all", "af-none");
    // "Compound" group: one tickbox per compound class (Controls, Contaminants).
    // Unticking a class removes its compounds from every gene (panel, volcanoes, gene
    // greying). Each tickbox shows only if that class has compounds; the group shows if
    // any class does. Its own collapsible group, like Plates / Activity.
    function wireCompoundToggle(id, hasSet, getOn, setOn) {
      var b = document.getElementById(id);
      if (!b) return false;
      if (!hasSet) { if (b.parentNode) b.parentNode.style.display = "none"; return false; }
      b.checked = getOn();   // reflect the configured default (may start unticked)
      b.addEventListener("change", function() {
        setOn(b.checked);
        page = 0;
        recolor3d();          // re-grey genes whose only compounds are in hidden classes
        if (pinned) renderPage();
      });
      return true;
    }
    var _hasCtrl = wireCompoundToggle("control-toggle", Object.keys(controlCompounds).length > 0,
                     function() { return controlOn; }, function(v) { controlOn = v; });
    var _hasCont = wireCompoundToggle("contaminant-toggle", Object.keys(contaminantCompounds).length > 0,
                     function() { return contaminantOn; }, function(v) { contaminantOn = v; });
    var _cg = document.getElementById("compound-group");
    if (_cg && (_hasCtrl || _hasCont)) _cg.style.display = "";
    // Compound-validation group (FBXO31 dependent/independent) — compound-centric mirror
    // of the target Validation filter; reuses buildGroup (its change handler re-runs the mask).
    var hasCmpValG = buildGroup(cmpValCats, tickedCmpVal, vcfBoxes, "vcf-all", "vcf-none");
    var _vcg = document.getElementById("validation-compound-group");
    if (_vcg && hasCmpValG) _vcg.style.display = "";
    // DepMap dependency group — generic checkbox group keyed by category.
    var hasDepG = buildGroup(depmapCats, tickedDep, dfBoxes, "df-all", "df-none");
    var _dg = document.getElementById("depmap-group");
    if (_dg && hasDepG) _dg.style.display = "";
    // Confidence + LoF benefit groups — generic checkbox groups keyed by category.
    var hasConfG = buildGroup(confCats, tickedConf, cnBoxes, "cn-all", "cn-none");
    var _cnG = document.getElementById("confidence-group");
    if (_cnG && hasConfG) _cnG.style.display = "";
    var hasLofG = buildGroup(lofCats, tickedLof, lfBoxes, "lf-all", "lf-none");
    var _lfG = document.getElementById("lof-group");
    if (_lfG && hasLofG) _lfG.style.display = "";
    // Target validation (Y/N) group — generic checkbox group keyed by "Yes"/"No".
    // onChange syncs the V-mode legend keys to the ticks (untick a box -> drop its legend key).
    var hasValG = buildGroup(valCats, tickedVal, vfBoxes, "vf-all", "vf-none", syncValLegendFromTicks);
    var _vg = document.getElementById("validation-group");
    if (_vg && hasValG) _vg.style.display = "";
    // Section labels: hide a section header if none of its groups are present.
    var _secC = document.getElementById("sec-compound");
    if (_secC) _secC.style.display = (hasPlateG || hasActG || _hasCtrl || _hasCont || hasCmpValG) ? "" : "none";
    var _secT = document.getElementById("sec-target");
    if (_secT) _secT.style.display = (hasDepG || hasConfG || hasLofG || hasValG) ? "" : "none";
    pf.style.display = "block";   // always shown — the Display (2D/3D) section is always present
    // clicking a group header (not the all/none spans) collapses/expands its boxes
    var _heads = document.querySelectorAll("#filter-panel .pf-head");
    for (var _h = 0; _h < _heads.length; _h++) {
      _heads[_h].addEventListener("click", function() { this.parentNode.classList.toggle("collapsed"); });
    }
    // collapsible whole-section header (PIN/HIDE) — toggles the section + hides #search-group via CSS
    var _secSearch = document.getElementById("sec-search");
    if (_secSearch) _secSearch.addEventListener("click", function() { this.classList.toggle("collapsed"); });

    // --- range sliders (R² / association / MS score) ---
    // Each axis has a dual handle (lo/hi). On change we slice every colour trace
    // (indices R.areaTraces) to the in-range subset, leaving the grey backdrop
    // (trace 0) full. Out-of-range genes therefore appear only as grey dots with
    // no customdata → no compound panel on hover. Labels auto-hide past labelMax.
    var R = window.__RANGES__;
    if (R && typeof Plotly !== "undefined") {
      var rp = document.getElementById("range-panel");
      rp.style.display = "block";          // always visible once sliders are configured
      var AX = ["x", "y", "z"];
      var els = {}, orig = {}, origColor = {};   // origColor[ti] = the trace's disease-area colour (D mode)
      function fmt(v) { return (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2)); }
      // Full per-area arrays come from the injected __AREA_DATA__ (plain numbers).
      // We must NOT read gd.data[ti].x — Plotly stores trace coords as base64
      // {dtype, bdata} objects, not JS arrays (.slice/.length would fail).
      var AREA = window.__AREA_DATA__ || [];
      function captureOrig() {
        orig = {}; origColor = {};
        R.areaTraces.forEach(function(ti, i) {
          var d = AREA[i] || {x: [], y: [], z: [], gene: [], hover: []};
          orig[ti] = {x: d.x, y: d.y, z: d.z, text: d.gene, cd: d.gene,
                      hover: d.hover || []};
          origColor[ti] = d.color || (gd.data[ti] && gd.data[ti].marker && gd.data[ti].marker.color);
        });
      }
      var lastMasks = {}, lastTotal = 0;
      // Range-panel tally: proteins + DISTINCT compounds currently SHOWN = in-range
      // ∪ pinned (pins override range/filters), with each protein's compounds still
      // gated by the class/plate/activity filters. Recomputed on filter change AND
      // on pin/unpin (via updateCountHook), reusing the stashed lastMasks.
      function updateCount() {
        var cmpSet = {}, protSet = {};
        R.areaTraces.forEach(function(ti) {
          var o = orig[ti], m = lastMasks[ti]; if (!o || !m) return;
          for (var k = 0; k < m.length; k++) if (m[k]) {
            protSet[o.text[k]] = 1; collectVisibleCompounds(o.text[k], cmpSet);
          }
        });
        Object.keys(shownPinSet()).forEach(function(g) { protSet[g] = 1; collectVisibleCompounds(g, cmpSet); });
        document.getElementById("rp-count").textContent =
          Object.keys(protSet).length + " proteins — " + Object.keys(cmpSet).length + " compounds";
      }
      // Current selection (in-range ∪ pinned) as CSV: one row per Batch Molecule-Batch ID
      // with the genes it hits joined by "; ". Returns {csv, nRows}.
      function buildExportCSV() {
        var map = {};
        R.areaTraces.forEach(function(ti) {
          var o = orig[ti], m = lastMasks[ti]; if (!o || !m) return;
          for (var k = 0; k < m.length; k++) if (m[k]) collectExport(o.text[k], map);
        });
        Object.keys(effectivePinSet()).forEach(function(g) { collectExport(g, map); });
        function cell(s) {
          s = String(s == null ? "" : s);
          return /[",\\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
        }
        var keys = Object.keys(map).sort();
        var lines = ["Batch Molecule-Batch ID,genes,Plate,Activity"];
        keys.forEach(function(k) {
          var r = map[k];
          lines.push([cell(r.bid), cell(Object.keys(r.genes).sort().join("; ")),
                      cell(r.plate), cell(r.act)].join(","));
        });
        return {csv: lines.join("\\n"), nRows: keys.length};
      }
      // Build gene-name labels (scene.annotations) for in-range genes, but only for
      // VISIBLE (legend-enabled) area traces, and capped to labelMax labels sampled
      // EVENLY across the MS-score range. Constant-size SVG => no GPU depth-scaling.
      // Capping instead of hide-all means widening the view keeps the top labels rather than clearing them
      // (bug 1); skipping legendonly traces means toggling a disease area hides its
      // labels along with its dots (bug 2).
      function refreshLabels() {
        var cand = [], pinSet = shownPinSet();   // exclude shown pins here; they label via the overlay path below
        R.areaTraces.forEach(function(ti) {
          var o = orig[ti], m = lastMasks[ti]; if (!o || !m) return;
          if (gd.data[ti] && gd.data[ti].visible === "legendonly") return;
          for (var k = 0; k < m.length; k++) if (m[k] && !pinSet[o.text[k]]) {
            if (hideOtherLabels && valCatOf(o.text[k]) !== "dependent") continue;   // Labels toggle: only dependent (+ pins) keep labels
            cand.push({x: o.x[k], y: o.y[k], z: o.z[k], text: o.text[k]});   // pinned genes label via the overlay trace
          }
        });
        if (R.labelMax !== undefined && cand.length > R.labelMax) {
          // Order by MS, then EVENLY sample across the range (stride) so labels spread
          // over the whole cloud instead of all clustering in the high-MS corner.
          cand.sort(function(a, b) { return b.z - a.z; });
          var stride = cand.length / R.labelMax, picked = [];
          for (var s = 0; s < cand.length && picked.length < R.labelMax; s += stride) {
            picked.push(cand[Math.floor(s)]);
          }
          cand = picked;
        }
        var _gx = window.__GENE_XYZ__ || {};   // pinned genes: always labelled (exempt from cap), same 11px font
        Object.keys(shownPinSet()).forEach(function(g) {
          var c = _gx[g]; if (c) cand.push({x: c[0], y: c[1], z: c[2], text: g});
        });
        var anns = cand.map(function(c) {
          return {x: c.x, y: c.y, z: c.z, text: c.text, showarrow: false,
                  yshift: 9, font: {size: 11, color: "#000"}};
        });
        // SAR (x) axis title as a scene annotation anchored to the x-axis midpoint (bottom-front
        // edge) — it rides the cube, so it stays ON the axis and rotates with it, unlike a paper
        // label. 3D ONLY: the 2D view looks straight down this axis and stays unlabelled by design.
        var _seg2d = document.querySelector("#disp-toggle .seg2d");
        if (R.x && R.y && R.z && !(_seg2d && _seg2d.classList.contains("active"))) {
          // gl3d renders its OWN x-axis title off-screen in this wide layout, so we place the label
          // as a scene annotation ON the SAR (x) axis. gl3d always draws that axis on the MS floor
          // (z=min) and on whichever association (y) edge faces the viewer at the bottom; that edge
          // is y_max when eye.y and eye.z share a sign, else y_min. Calibrated against the rendered
          // x-ticks at default / side / below cameras, so the label rides the axis through rotation.
          var _eye = (gd._fullLayout.scene && gd._fullLayout.scene.camera && gd._fullLayout.scene.camera.eye) || {y: 1, z: 1};
          anns.push({x: (R.x.min + R.x.max) / 2,
                     y: (_eye.y * _eye.z > 0) ? R.y.max : R.y.min,
                     z: R.z.min,
                     text: "SAR predictability", showarrow: false, yshift: -22,
                     font: {size: 13, color: "#2a3f5f"}});
        }
        // Labels-off + 2D: after painting the labels at their dots, spread them vertically with
        // leader lines so the (few) dependent labels don't overlap. In 2D there's no SAR-axis
        // annotation, so anns == the gene labels 1:1 with cand. Declutter needs the rendered box
        // sizes, so it runs on the next frame once the SVG <text> exist.
        var _decl2d = hideOtherLabels && (_seg2d && _seg2d.classList.contains("active")) && cand.length > 1;
        var _rl = Plotly.relayout(gd, {"scene.annotations": anns});
        if (_decl2d && _rl && _rl.then) _rl.then(function () { requestAnimationFrame(function () { declutterLabels(cand); }); });
      }
      // Greedy leader-line declutter for the 2D labels-off view (see refreshLabels): measure each
      // rendered label box (gl3d annotations are real DOM <text class="annotation-text">), then walk
      // them top-to-bottom and drop any label that would overlap an already-placed one (sharing an x
      // column) below it, drawing a short arrow from the moved label back to its dot.
      var LBL_LIFT = 14, LBL_GAP = 2;
      function declutterLabels(cand) {
        var box = {}, texts = document.querySelectorAll(".annotation-text");
        for (var t = 0; t < texts.length; t++) box[(texts[t].textContent || "").trim()] = texts[t].getBoundingClientRect();
        var items = [];
        cand.forEach(function (c, idx) {
          var b = box[c.text]; if (!b) return;
          // dot screen pos ≈ label-box centre shifted back down by the 9px yshift used at paint time
          items.push({idx: idx, cx: b.x + b.width / 2, dotY: b.y + b.height / 2 + 9, w: b.width, h: b.height, ly: 0});
        });
        if (items.length < 2) return;
        items.forEach(function (o) { o.ly = o.dotY - LBL_LIFT; });   // start LIFT px above the dot
        items.sort(function (a, b) { return a.dotY - b.dotY; });      // top-to-bottom
        for (var i = 0; i < items.length; i++) {
          var a = items[i];
          for (var j = 0; j < i; j++) {
            var p = items[j];
            if (Math.abs(a.cx - p.cx) >= (a.w + p.w) / 2) continue;  // different x column -> independent
            if (a.ly - a.h / 2 < p.ly + p.h / 2 + LBL_GAP)           // would overlap p -> drop below it
              a.ly = p.ly + p.h / 2 + LBL_GAP + a.h / 2;
          }
        }
        var anns2 = cand.map(function (c) {
          return {x: c.x, y: c.y, z: c.z, text: c.text, font: {size: 11, color: "#000"},
                  showarrow: false, yshift: LBL_LIFT};                // unmoved: no arrow, sits LIFT px up
        });
        items.forEach(function (o) {
          if (o.ly > o.dotY - LBL_LIFT + 0.5) {                       // displaced -> leader line to the dot
            var a = anns2[o.idx]; delete a.yshift;
            a.showarrow = true; a.ax = 0; a.ay = o.ly - o.dotY;       // text pixel offset from the dot
            a.arrowhead = 2; a.arrowsize = 1; a.arrowwidth = 1; a.arrowcolor = "#888"; a.standoff = 2;
          }
        });
        Plotly.relayout(gd, {"scene.annotations": anns2});
      }
      function applyRanges() {
        var b = {};
        AX.forEach(function(a) {
          var loV = parseFloat(els[a].lo.value), hiV = parseFloat(els[a].hi.value);
          if (loV > hiV) { var t = loV; loV = hiV; hiV = t; }
          // write the numbers into the editable spans (skip the one being typed in)
          if (document.activeElement !== els[a].loTxt) els[a].loTxt.textContent = fmt(loV);
          if (document.activeElement !== els[a].hiTxt) els[a].hiTxt.textContent = fmt(hiV);
          // A range <input> snaps to `step`, so a handle at the very end can land
          // just shy of the data extreme and drop a boundary gene. Treat a handle
          // within one step of its limit as unbounded (filter below is >= / <=).
          var st = R[a].step || 0;
          b[a] = [(loV <= R[a].min + st) ? -Infinity : loV,
                  (hiV >= R[a].max - st) ?  Infinity : hiV];
        });
        // The MS (z) slider filters each compound experiment by its own MS score, not the gene's
        // plotted z — so dots keep their position while the panel prunes out-of-range hits.
        msLo = b.z[0]; msHi = b.z[1];
        var total = 0, masks = {}, _pinSet = shownPinSet();
        R.areaTraces.forEach(function(ti) {
          var o = orig[ti]; if (!o) return;
          var m = [];
          for (var k = 0; k < o.x.length; k++) {
            // solo mode: show ONLY pinned genes (all sliders/ticks bypassed); otherwise the
            // gene must be in slider range AND have a compound on a ticked plate+activity.
            var inr = soloPins
              ? !!_pinSet[o.text[k]]
              : (o.x[k] >= b.x[0] && o.x[k] <= b.x[1]
                   && o.y[k] >= b.y[0] && o.y[k] <= b.y[1]
                   // z (MS) is NOT range-tested on the gene's fixed position — the MS window (msLo/msHi)
                   // is applied per compound experiment inside geneHasVisibleCompound instead.
                   && geneHasVisibleCompound(o.text[k])
                   && depAllowed(o.text[k])
                   && confAllowed(o.text[k])
                   && lofAllowed(o.text[k])
                   && valAllowed(o.text[k])
                   && (COLOR_MODE !== "V" || valCatShown[valCatOf(o.text[k])] !== false)  // V-mode legend category filter
                   && !isHiddenGene(o.text[k]));   // hidden genes/compound-targets drop from the view
            m.push(inr); if (inr) total++;
          }
          masks[ti] = m;
        });
        // Mutate the trace data directly, then force a full redraw (Plotly.restyle of
        // x/y/z on a gl3d scatter3d updates the data but doesn't reliably repaint the
        // 3D scene — Plotly.redraw() does).
        var urx = [], ury = [], urz = [], urs = [], urc = [];   // shared ring-underlay: coords, sizes, colours
        // FBXO31-dependent-on-top: in the 2D orthographic view the camera looks straight down the
        // x (SAR) axis, so a point's x sets ONLY its depth, not its on-screen y/z position. Pushing
        // dependent genes to a plotted x just past the data max brings their full circles in front
        // of every other dot (which sits at x <= R.x.max) without moving them on screen. Bump the
        // plotted copy only (fx / ring underlay) — o.x, the mask, hover and labels keep the real x.
        // 3D shows the SAR axis, so no bump there (a rotatable scene has no stable "on top").
        var _seg2dA = document.querySelector("#disp-toggle .seg2d");
        var _is2d = !!(_seg2dA && _seg2dA.classList.contains("active"));
        var _frontX = R.x.max + ((R.x.max - R.x.min) || 1) * 0.05;
        function _depthX(g, x) { return (_is2d && valCatOf(g) === "dependent") ? _frontX : x; }
        R.areaTraces.forEach(function(ti) {
          var o = orig[ti], m = masks[ti]; if (!o || !m || !gd.data[ti]) return;
          var fx = [], fy = [], fz = [], ft = [], fcd = [], fhov = [];
          for (var k = 0; k < m.length; k++) if (m[k]) {
            fx.push(_depthX(o.text[k], o.x[k])); fy.push(o.y[k]); fz.push(o.z[k]);
            ft.push(o.text[k]); fcd.push(o.cd[k]); fhov.push(o.hover[k]);
          }
          var tr = gd.data[ti];
          tr.x = fx; tr.y = fy; tr.z = fz; tr.text = ft; tr.customdata = fcd;
          tr.hovertext = fhov;   // keep the tooltip aligned with the filtered points
          // V mode: light fill per FBXO31 category; D mode: solid disease colour. The dark ring is
          // NOT marker.line (gl3d caps its width) — it's the underlay dot drawn beneath each fill.
          if (tr.marker) {
            var szs = ft.map(sizeOf);   // static per-gene size = #compounds it's significant in
            tr.marker.size = szs;
            if (!tr.marker.line) tr.marker.line = {};
            tr.marker.line.width = 0;
            tr.marker.color = (COLOR_MODE === "V") ? ft.map(valFillOf) : origColor[ti];
            for (var j = 0; j < ft.length; j++) {
              urx.push(fx[j]); ury.push(fy[j]); urz.push(fz[j]);
              urs.push(szs[j] + 2 * RING_PX);
              urc.push(ft[j] === clickedGene ? CLICK_RING
                       : (COLOR_MODE === "V" ? valRingOf(ft[j]) : "#333"));   // green ring = clicked gene
            }
          }
        });
        // paint the shared ring underlay (rendered before the fills -> the exposed rim = the ring)
        if (AREA_RING_TRACE != null && gd.data[AREA_RING_TRACE]) {
          var _ur = gd.data[AREA_RING_TRACE];
          _ur.x = urx; _ur.y = ury; _ur.z = urz;
          if (!_ur.marker) _ur.marker = {};
          _ur.marker.size = urs; _ur.marker.color = urc;
        }
        // Labels are rebuilt by refreshLabels() (scene.annotations) — see there for the
        // visible-traces + top-N-by-MS logic. Stash the masks/total so a later legend
        // toggle can re-derive labels without recomputing the range filter.
        lastMasks = masks; lastTotal = total;
        buildPinTraceHook();   // refresh pin overlay: drop pins with no compound on the ticked plates
        fitZ();
        Plotly.redraw(gd);
        refreshLabels();
        updateCount();
      }
      // z axis top = the highest shown gene (shown pins too) + R.zFitPad of the z span, so the dots fill
      // the height; the floor stays at the data min. No gene shows -> autorange (the backdrop = all genes).
      // Sets gd.layout only (the caller redraws); returns true when the range changed.
      var _zFit = null;
      function fitZ() {
        if (R.zFitPad == null) return false;
        var top = -Infinity, xyz = window.__GENE_XYZ__ || {};
        R.areaTraces.forEach(function(ti) {
          var o = orig[ti], m = lastMasks[ti], vis = gd.data[ti] && gd.data[ti].visible;
          if (!o || !m || vis === "legendonly" || vis === false) return;
          for (var k = 0; k < m.length; k++) if (m[k] && o.z[k] > top) top = o.z[k];
        });
        Object.keys(shownPinSet()).forEach(function(g) { if (xyz[g] && xyz[g][2] > top) top = xyz[g][2]; });
        var span = top - R.z.min;
        var rng = span > 0 ? [R.z.min - R.zFitPad * span, top + R.zFitPad * span] : null;
        if (String(rng) === String(_zFit)) return false;
        _zFit = rng;
        var sc = gd.layout.scene || (gd.layout.scene = {}), za = sc.zaxis || (sc.zaxis = {});
        if (rng) { za.range = rng; za.autorange = false; } else { delete za.range; za.autorange = true; }
        return true;
      }
      recolor3d = applyRanges;   // let the Plate/Activity checkboxes re-colour too
      // Coalesce slider-drag 'input' events to one applyRanges per animation frame — a fast
      // drag fires dozens of events, each an O(n) mask + Plotly.redraw; one run/frame is plenty.
      var _rafApply = 0;
      function scheduleApply() {
        if (_rafApply) return;
        _rafApply = requestAnimationFrame(function() { _rafApply = 0; applyRanges(); });
      }
      refreshLabelsHook = refreshLabels;   // expose to the pin block (label dedup)
      updateCountHook = updateCount;       // expose to the pin block (tally includes pins)
      exportCSVHook = buildExportCSV;      // expose to the download block
      fitZHook = fitZ;                     // expose to the pin block (a pin can raise the z top)
      // Toggling a disease area in the legend changes trace visibility (plotly fires
      // plotly_restyle); re-fit z and re-derive labels so hidden areas drop their labels too.
      if (gd.on) gd.on("plotly_restyle", function() { if (fitZ()) Plotly.redraw(gd); refreshLabels(); });
      // Re-place the SAR axis annotation when the camera rotates (it must follow the front-bottom
      // x-edge). React ONLY to camera changes — not our own scene.annotations relayout — to avoid a
      // loop; rAF-debounce so a rotate drag coalesces to one rebuild per frame.
      var _camRaf = 0;
      if (gd.on) gd.on("plotly_relayout", function(e) {
        if (!e || _camRaf) return;
        if (!Object.keys(e).some(function(k) { return k.indexOf("camera") !== -1; })) return;
        _camRaf = requestAnimationFrame(function() { _camRaf = 0; refreshLabels(); });
      });
      // V-mode legend keys are empty proxy traces, so Plotly's default toggle would do nothing
      // to the real points (they live in the disease-area traces). Intercept click/double-click on
      // those keys and filter the points by FBXO31 category instead. Click = toggle one category;
      // double-click = isolate it (or restore all if it's already the only one shown). Non-validation
      // legend keys (disease areas in D mode) keep Plotly's default behaviour (return true).
      function _valCatOfCurve(ti) {
        var i = VAL_LEGEND_TRACES.indexOf(ti);
        return i === -1 ? null : VAL_CATS[i];
      }
      function _syncValLegendDim() {
        // dim a hidden category's legend key by parking its proxy trace at "legendonly"
        VAL_LEGEND_TRACES.forEach(function(ti, i) {
          if (gd.data[ti]) gd.data[ti].visible = (valCatShown[VAL_CATS[i]] === false) ? "legendonly" : true;
        });
      }
      setOtherHook = function(on) { valCatShown.rest = on; _syncValLegendDim(); };   // the caller re-runs the mask
      if (gd.on) gd.on("plotly_legendclick", function(e) {
        var cat = _valCatOfCurve(e && e.curveNumber); if (!cat) return true;
        valCatShown[cat] = (valCatShown[cat] === false);   // toggle
        _syncValLegendDim(); recolor3d();
        return false;
      });
      if (gd.on) gd.on("plotly_legenddoubleclick", function(e) {
        var cat = _valCatOfCurve(e && e.curveNumber); if (!cat) return true;
        var onlyThis = valCatShown[cat] && VAL_CATS.every(function(c) { return c === cat ? valCatShown[c] : !valCatShown[c]; });
        VAL_CATS.forEach(function(c) { valCatShown[c] = onlyThis ? true : (c === cat); });   // isolate, or restore all
        _syncValLegendDim(); recolor3d();
        return false;
      });
      AX.forEach(function(a) {
        var cfg = R[a];
        var lo = document.getElementById(a + "-lo");
        var hi = document.getElementById(a + "-hi");
        [lo, hi].forEach(function(s) { s.min = cfg.min; s.max = cfg.max; s.step = cfg.step; });
        lo.value = (cfg.lo !== undefined ? cfg.lo : cfg.min);   // default = focused corner box
        hi.value = (cfg.hi !== undefined ? cfg.hi : cfg.max);
        document.getElementById(a + "-name").textContent = cfg.label;
        // turn the "lo – hi" readout into two click-to-edit numbers
        var val = document.getElementById(a + "-val");
        val.innerHTML = '<span class="rp-edit rp-lo" contenteditable="true" ' +
          'inputmode="decimal" spellcheck="false"></span> – ' +
          '<span class="rp-edit rp-hi" contenteditable="true" inputmode="decimal" spellcheck="false"></span>';
        els[a] = {lo: lo, hi: hi, val: val,
                  loTxt: val.querySelector(".rp-lo"), hiTxt: val.querySelector(".rp-hi")};
        lo.addEventListener("input", scheduleApply);
        hi.addEventListener("input", scheduleApply);
        // commit a hand-typed number: clamp to [min,max], keep lo <= hi, then re-filter.
        // Editing the lo number moves the lo handle (and vice-versa); invalid input reverts.
        function commitEdit(isLo, span) {
          var v = parseFloat((span.textContent || "").replace(/[^0-9.eE+-]/g, ""));
          if (!isFinite(v)) { applyRanges(); return; }   // revert display to current value
          v = Math.max(cfg.min, Math.min(cfg.max, v));
          if (isLo) { els[a].lo.value = Math.min(v, parseFloat(els[a].hi.value)); }
          else      { els[a].hi.value = Math.max(v, parseFloat(els[a].lo.value)); }
          applyRanges();
        }
        [[true, els[a].loTxt], [false, els[a].hiTxt]].forEach(function (p) {
          p[1].addEventListener("blur", function () { commitEdit(p[0], p[1]); });
          p[1].addEventListener("keydown", function (e) {
            if (e.key === "Enter") { e.preventDefault(); p[1].blur(); }        // Enter commits
            else if (e.key === "Escape") {                                     // Esc reverts
              e.preventDefault();
              p[1].textContent = fmt(parseFloat((p[0] ? els[a].lo : els[a].hi).value));
              p[1].blur();   // blur then commits this restored (unchanged) value = no-op
            }
          });
        });
      });
      document.getElementById("rp-reset").addEventListener("click", function() {
        AX.forEach(function(a) {
          els[a].lo.value = (R[a].lo !== undefined ? R[a].lo : R[a].min);
          els[a].hi.value = (R[a].hi !== undefined ? R[a].hi : R[a].max);
        });
        applyRanges();
      });
      // gd.data may not be populated at DOMContentLoaded — poll briefly, then init.
      var _need = R.areaTraces.length ? R.areaTraces[R.areaTraces.length - 1] : 0;
      (function tryInit(n) {
        if (gd.data && gd.data.length > _need) { captureOrig(); applyRanges(); }
        else if (n > 0) { setTimeout(function() { tryInit(n - 1); }, 100); }
        else { captureOrig(); applyRanges(); }
      })(50);
    }

    // --- gene search + pin overlay --------------------------------------------------
    // A search box with substring autocomplete; pinning a gene shows it as a gold
    // diamond on the dedicated overlay trace (window.__PIN_TRACE__) that no filter
    // touches, so it stays visible regardless of sliders/ticks. Hovering it still
    // opens the compound panel (customdata=gene), whose contents respect activity/plate.
    (function() {
      var PIN_TRACE = window.__PIN_TRACE__;
      var ALL_GENES = window.__ALL_GENES__ || [];
      var ALL_COMPOUNDS = window.__ALL_COMPOUNDS__ || [];
      var GENE_XYZ  = window.__GENE_XYZ__ || {};
      var GENE_COLOR = window.__GENE_COLOR__ || {};
      var COMPOUND_GENES = window.__COMPOUND_GENES__ || {};
      var searchEl = document.getElementById("gene-search");
      var acEl     = document.getElementById("gene-ac");
      var selBtn   = document.getElementById("select-btn");
      var boxEl    = document.getElementById("pinned-box");
      var toggleEl = document.getElementById("pin-toggle");
      var toggleCb = document.getElementById("pin-toggle-cb");
      var toggleN  = document.getElementById("pin-toggle-n");
      var hideEl    = document.getElementById("hide-search");
      var hideAcEl  = document.getElementById("hide-ac");
      var hideBtn   = document.getElementById("hide-btn");
      var hideBoxEl = document.getElementById("hidden-box");
      if (!searchEl || !boxEl || PIN_TRACE == null) return;

      // Mutate the pin overlay trace from the shown pin set. A pin stays visible even
      // with no compound on the ticked plates/activities; its shape reflects selection
      // state — CIRCLE when it has a visible compound (looks like a normal in-selection
      // dot), DIAMOND (losange) when it doesn't. No redraw — the caller repaints, so
      // applyRanges can fold this into its single Plotly.redraw.
      function buildPinTrace() {
        var genes = Object.keys(shownPinSet());
        var xs = [], ys = [], zs = [], ts = [], cds = [], hov = [], cols = [], syms = [], szs = [], rss = [], rcs = [];
        genes.forEach(function(g) {
          var c = GENE_XYZ[g]; if (!c) return;
          xs.push(c[0]); ys.push(c[1]); zs.push(c[2]); ts.push(g); cds.push(g); hov.push(g);
          cols.push(GENE_COLOR[g] || "#1D3557");   // colour by disease/pharma category
          syms.push(geneHasVisibleCompound(g) ? "circle" : "diamond");
          var s = sizeOf(g); szs.push(s); rss.push(s + 2 * RING_PX);   // fill size + ring-underlay size
          rcs.push(g === clickedGene ? CLICK_RING : "#333");           // green ring = clicked gene
        });
        if (gd.data && gd.data[PIN_TRACE]) {
          var tr = gd.data[PIN_TRACE];
          tr.x = xs; tr.y = ys; tr.z = zs; tr.text = ts; tr.customdata = cds; tr.hovertext = hov;
          tr.marker.color = cols; tr.marker.symbol = syms; tr.marker.size = szs;
          // pin ring underlay: larger dot per pin (same symbol), drawn beneath the pin fill
          if (PIN_RING_TRACE != null && gd.data[PIN_RING_TRACE]) {
            var ur = gd.data[PIN_RING_TRACE];
            ur.x = xs; ur.y = ys; ur.z = zs;
            if (!ur.marker) ur.marker = {};
            ur.marker.size = rss; ur.marker.symbol = syms; ur.marker.color = rcs;
          }
          return true;
        }
        return false;
      }
      buildPinTraceHook = buildPinTrace;   // let applyRanges refresh pins on plate/activity changes
      function redrawPins() {
        var wasSolo = soloPins;
        if (Object.keys(effectivePinSet()).length === 0) soloPins = false;   // no pins left -> leave solo
        if (soloPins || wasSolo) {
          recolor3d();           // solo enter/refresh/exit changes the area filter -> re-run it
        } else if (typeof Plotly !== "undefined" && buildPinTrace()) {
          fitZHook();            // a pin above the z top raises it
          Plotly.redraw(gd);
        }
        refreshLabelsHook();   // pinned genes label via scene.annotations (dedup with range labels)
        updateCountHook();     // pinned proteins + their compounds enter the tally
        refreshToggle();       // show/position the master toggle and update its count
      }
      // Master "show pinned genes" toggle, docked just under the Plotly legend.
      function placePinToggle() {
        if (!toggleEl || toggleEl.style.display === "none") return;
        var lg = gd.querySelector(".legend");   // Plotly's SVG legend group
        if (lg) {
          var r = lg.getBoundingClientRect();
          toggleEl.style.top  = (r.bottom + 6) + "px";
          toggleEl.style.left = r.left + "px";
          toggleEl.style.right = "auto";
        } else {                                 // legend not drawn yet — fall back to top-right
          toggleEl.style.top = (TABH + 64) + "px"; toggleEl.style.right = "18px"; toggleEl.style.left = "auto";
        }
      }
      function refreshToggle() {
        if (!toggleEl) return;
        var n = Object.keys(effectivePinSet()).length;   // pins exist regardless of the view toggle
        if (n > 0) {
          toggleN.textContent = "(" + n + ")";
          toggleCb.checked = showPins;
          toggleEl.classList.toggle("solo", soloPins);
          var soloEl = document.getElementById("pin-toggle-solo");
          if (soloEl) soloEl.textContent = soloPins ? " · only" : "";
          toggleEl.title = soloPins
            ? "Showing ONLY pinned genes — double-click to show all genes again"
            : "Show or hide pinned genes (double-click to show ONLY pinned genes)";
          toggleEl.style.display = "block";
          placePinToggle();
        } else {
          soloPins = false;
          toggleEl.classList.remove("solo");
          toggleEl.style.display = "none";
        }
      }
      if (toggleCb) toggleCb.addEventListener("change", function() {
        showPins = toggleCb.checked; redrawPins();
      });
      // Double-click the toggle = "solo" the pins: show ONLY pinned genes, hide the rest
      // (double-click again to restore). Mirrors Plotly's legend double-click-to-isolate.
      if (toggleEl) toggleEl.addEventListener("dblclick", function(e) {
        e.preventDefault();
        if (Object.keys(effectivePinSet()).length === 0) return;   // nothing pinned -> nothing to solo
        soloPins = !soloPins;
        if (soloPins) { showPins = true; toggleCb.checked = true; }   // must be showing pins to solo them
        recolor3d();       // re-filter the area traces (solo on: only pins; off: full filters)
        refreshToggle();
      });
      window.addEventListener("resize", placePinToggle);
      if (gd && gd.on) gd.on("plotly_afterplot", placePinToggle);   // legend moves on 2D/3D + relayout
      if (gd && gd.on) gd.on("plotly_afterplot", positionSizeLegend);   // keep the size key pinned above the legend
      function nTargets(c) {
        return (COMPOUND_GENES[c] || []).filter(function(g) { return GENE_XYZ[g]; }).length;
      }
      function renderBox() {
        // hide supersedes pin in the chip list: a pinned item that's also hidden shows
        // only in the Hidden box (it reappears here when unhidden — the pin is retained).
        var gs = pinnedGenes.filter(function(g) { return hiddenGenes.indexOf(g) === -1; });
        var cs = pinnedCompounds.filter(function(c) { return hiddenCompounds.indexOf(c) === -1; });
        var total = gs.length + cs.length;
        if (!total) { boxEl.style.display = "none"; boxEl.innerHTML = ""; return; }
        boxEl.style.display = "block";
        var h = '<div class="pin-hd">Pinned (' + total + ') <span id="pin-clear">clear</span></div>';
        cs.forEach(function(c) {
          h += '<span class="pin-chip pin-cmp">' + c + ' <span class="pin-n">(' + nTargets(c) + ')</span>'
             + '<span class="pin-x" data-c="' + c + '">×</span></span>';
        });
        gs.forEach(function(g) {
          h += '<span class="pin-chip">' + g + '<span class="pin-x" data-g="' + g + '">×</span></span>';
        });
        boxEl.innerHTML = h;
      }
      function pinGene(g) {
        if (!g || !GENE_XYZ[g] || pinnedGenes.indexOf(g) !== -1) return;
        pinnedGenes.push(g); redrawPins(); renderBox();
      }
      function unpinGene(g) {
        var i = pinnedGenes.indexOf(g);
        if (i >= 0) { pinnedGenes.splice(i, 1); redrawPins(); renderBox(); }
      }
      function pinCompound(c) {
        if (!c || !COMPOUND_GENES[c] || pinnedCompounds.indexOf(c) !== -1) return;
        pinnedCompounds.push(c); redrawPins(); renderBox();
      }
      function unpinCompound(c) {
        var i = pinnedCompounds.indexOf(c);
        if (i >= 0) { pinnedCompounds.splice(i, 1); redrawPins(); renderBox(); }
      }
      // expose toggles for click-to-pin (dot -> gene, panel row -> compound)
      togglePinGene = function(g) {
        if (!g) return;
        if (pinnedGenes.indexOf(g) !== -1) unpinGene(g); else pinGene(g);
      };
      togglePinCompound = function(c) {
        if (!c) return;
        if (pinnedCompounds.indexOf(c) !== -1) unpinCompound(c); else pinCompound(c);
      };
      // --- HIDE: directly-hidden genes/compounds; recolor3d re-runs the mask (which now
      // excludes hidden) so hidden dots vanish; redrawPins drops them from the overlay too.
      function afterHideChange() {
        rebuildHidden(); recolor3d(); redrawPins(); renderHideBox(); renderBox();
        // re-render the open compound panel so a hidden compound's thumbnail drops live
        if (box && box.style.display !== "none" && currentGene) renderPage();
      }
      function hideGene(g) {
        if (!g || !GENE_XYZ[g] || hiddenGenes.indexOf(g) !== -1) return;
        hiddenGenes.push(g); afterHideChange();
      }
      function unhideGene(g) {
        var i = hiddenGenes.indexOf(g);
        if (i >= 0) { hiddenGenes.splice(i, 1); afterHideChange(); }
      }
      function hideCompound(c) {
        if (!c || !COMPOUND_GENES[c] || hiddenCompounds.indexOf(c) !== -1) return;
        hiddenCompounds.push(c); afterHideChange();
      }
      function unhideCompound(c) {
        var i = hiddenCompounds.indexOf(c);
        if (i >= 0) { hiddenCompounds.splice(i, 1); afterHideChange(); }
      }
      toggleHideGene = function(g) {
        if (!g) return;
        if (hiddenGenes.indexOf(g) !== -1) unhideGene(g); else hideGene(g);
      };
      toggleHideCompound = function(c) {
        if (!c) return;
        if (hiddenCompounds.indexOf(c) !== -1) unhideCompound(c); else hideCompound(c);
      };
      function renderHideBox() {
        var total = hiddenGenes.length + hiddenCompounds.length;
        if (!total) { hideBoxEl.style.display = "none"; hideBoxEl.innerHTML = ""; return; }
        hideBoxEl.style.display = "block";
        var h = '<div class="pin-hd">Hidden (' + total + ') <span id="hide-clear">clear</span></div>';
        hiddenCompounds.forEach(function(c) {
          h += '<span class="pin-chip hide-chip">' + c + ' <span class="pin-n">(' + nTargets(c) + ')</span>'
             + '<span class="pin-x" data-c="' + c + '">×</span></span>';
        });
        hiddenGenes.forEach(function(g) {
          h += '<span class="pin-chip hide-chip">' + g + '<span class="pin-x" data-g="' + g + '">×</span></span>';
        });
        hideBoxEl.innerHTML = h;
      }
      // re-render pins/hides from the (externally mutated) arrays — used by session-load
      applyPinHideHook = function() { rebuildHidden(); redrawPins(); renderBox(); renderHideBox(); };

      // mutually-exclusive click modes: Pin (orange) / Hide (red)
      function setMode(mode) {       // "", "pin", "hide"
        clickMode = mode;
        if (selBtn) selBtn.classList.toggle("active", mode === "pin");
        if (hideBtn) hideBtn.classList.toggle("active", mode === "hide");
        document.body.classList.toggle("select-mode", mode === "pin");
        document.body.classList.toggle("hide-mode", mode === "hide");
      }
      if (selBtn) selBtn.addEventListener("click", function() { setMode(clickMode === "pin" ? "" : "pin"); });
      if (hideBtn) hideBtn.addEventListener("click", function() { setMode(clickMode === "hide" ? "" : "hide"); });

      function pinChoice(ch) { if (ch) { if (ch.t === "cmp") pinCompound(ch.v); else pinGene(ch.v); } }
      function hideChoice(ch) { if (ch) { if (ch.t === "cmp") hideCompound(ch.v); else hideGene(ch.v); } }
      function exactMatch(q) {
        q = (q || "").trim().toUpperCase(); if (!q) return null;
        for (var i = 0; i < ALL_GENES.length; i++)
          if (ALL_GENES[i].toUpperCase() === q) return {v: ALL_GENES[i], t: "gene"};
        for (var j = 0; j < ALL_COMPOUNDS.length; j++)
          if (ALL_COMPOUNDS[j].toUpperCase() === q) return {v: ALL_COMPOUNDS[j], t: "cmp"};
        return null;
      }
      // generic substring autocomplete over genes + compounds; onPick({v,t}) does the action
      function wireSearch(inp, ac, onPick) {
        var items = [], data = [], active = -1;
        function hilite() { for (var i = 0; i < items.length; i++) items[i].className = "ac-item" + (i === active ? " active" : ""); }
        function chosen() { if (active >= 0 && data[active]) return data[active]; return exactMatch(inp.value) || data[0] || null; }
        function render() {
          var q = (inp.value || "").trim().toUpperCase();
          ac.innerHTML = ""; items = []; data = []; active = -1;
          if (!q) { ac.style.display = "none"; return; }
          var matches = [];
          for (var i = 0; i < ALL_GENES.length && matches.length < 12; i++)
            if (ALL_GENES[i].toUpperCase().indexOf(q) !== -1) matches.push({v: ALL_GENES[i], t: "gene"});
          for (var j = 0; j < ALL_COMPOUNDS.length && matches.length < 12; j++)
            if (ALL_COMPOUNDS[j].toUpperCase().indexOf(q) !== -1) matches.push({v: ALL_COMPOUNDS[j], t: "cmp"});
          if (!matches.length) { ac.innerHTML = '<div class="ac-empty">no match</div>'; ac.style.display = "block"; return; }
          matches.forEach(function(mm) {
            var d = document.createElement("div"); d.className = "ac-item";
            d.innerHTML = mm.v + (mm.t === "cmp" ? ' <span class="ac-tag">compound</span>' : '');
            d.addEventListener("mousedown", function(e) { e.preventDefault(); onPick(mm); inp.value = ""; render(); });
            ac.appendChild(d); items.push(d); data.push(mm);
          });
          ac.style.display = "block";
        }
        inp.addEventListener("input", render);
        inp.addEventListener("keydown", function(e) {
          if (e.key === "ArrowDown") { e.preventDefault(); active = Math.min(active + 1, items.length - 1); hilite(); }
          else if (e.key === "ArrowUp") { e.preventDefault(); active = Math.max(active - 1, 0); hilite(); }
          else if (e.key === "Enter") { e.preventDefault(); onPick(chosen()); inp.value = ""; render(); }
          else if (e.key === "Escape") { inp.value = ""; render(); }
        });
        document.addEventListener("click", function(e) { if (e.target !== inp && !ac.contains(e.target)) ac.style.display = "none"; });
      }
      wireSearch(searchEl, acEl, pinChoice);
      if (hideEl && hideAcEl) wireSearch(hideEl, hideAcEl, hideChoice);
      // a pasted list pins every gene or compound that it names (exact name, any case), with one redraw
      searchEl.addEventListener("paste", function (e) {
        var t = e.clipboardData.getData("text").trim(), hit = {}, miss = [];
        if (!/[^\\w.\\-]/.test(t)) return;   // one name: the autocomplete, as before
        e.preventDefault();
        t.split(/[^\\w.\\-]+/).filter(Boolean).forEach(function (q) {
          var ch = exactMatch(q);
          if (ch) hit[ch.t + ":" + ch.v] = ch; else if (miss.indexOf(q) === -1) miss.push(q);
        });
        var chs = Object.keys(hit).map(function (k) { return hit[k]; });
        chs.forEach(function (ch) {
          var a = ch.t === "cmp" ? pinnedCompounds : pinnedGenes;
          if (a.indexOf(ch.v) === -1) a.push(ch.v);
        });
        if (chs.length) { redrawPins(); renderBox(); }
        var d = document.createElement("div");
        d.className = "ac-empty";
        d.textContent = chs.length + " of " + (chs.length + miss.length) + " pinned" + (miss.length ? " · not found: " + miss.join(", ") : "");
        acEl.replaceChildren(d); acEl.style.display = "block";
      });

      boxEl.addEventListener("click", function(e) {
        if (e.target.id === "pin-clear") { pinnedGenes = []; pinnedCompounds = []; redrawPins(); renderBox(); }
        else if (e.target.classList.contains("pin-x")) {
          if (e.target.getAttribute("data-c")) unpinCompound(e.target.getAttribute("data-c"));
          else unpinGene(e.target.getAttribute("data-g"));
        }
      });
      if (hideBoxEl) hideBoxEl.addEventListener("click", function(e) {
        if (e.target.id === "hide-clear") { hiddenGenes = []; hiddenCompounds = []; afterHideChange(); }
        else if (e.target.classList.contains("pin-x")) {
          if (e.target.getAttribute("data-c")) unhideCompound(e.target.getAttribute("data-c"));
          else unhideGene(e.target.getAttribute("data-g"));
        }
      });
    })();

    // Shared file-save: a standalone file:// page can't write silently, so use the OS save
    // dialog (showSaveFilePicker — lets you pick a folder, e.g. next to the HTML) when available,
    // else a normal browser download. Returns 'picker' | 'download' | 'cancel' so each caller
    // words its own status note.
    async function saveBlob(blob, name, types) {
      try {
        if (window.showSaveFilePicker) {
          var h = await window.showSaveFilePicker({suggestedName: name, types: types});
          var w = await h.createWritable(); await w.write(blob); await w.close();
          return {method: "picker", name: h.name};
        }
      } catch (e) { if (e && e.name === "AbortError") return {method: "cancel", name: name}; }   // else fall through
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = name;
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      setTimeout(function() { URL.revokeObjectURL(a.href); }, 1000);
      return {method: "download", name: name};
    }

    // --- download selection (CSV) ---------------------------------------------------
    // Exports the current selection (in-range ∪ pinned proteins) as
    // "Batch Molecule-Batch ID,genes".
    (function() {
      var btn  = document.getElementById("dl-btn");
      var note = document.getElementById("dl-note");
      if (!btn) return;
      function fname() {   // timestamped default; the browser save dialog lets you rename
        var d = new Date(), p = function(n) { return (n < 10 ? "0" : "") + n; };
        return "" + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate())
             + "_" + p(d.getHours()) + "_" + p(d.getMinutes()) + "_" + p(d.getSeconds()) + ".csv";
      }
      btn.addEventListener("click", async function() {
        var out = exportCSVHook();
        if (!out) { note.textContent = "export unavailable (no range data)"; return; }
        if (!out.nRows) { note.textContent = "current selection is empty"; return; }
        var r = await saveBlob(new Blob([out.csv], {type: "text/csv;charset=utf-8"}), fname(),
          [{description: "CSV", accept: {"text/csv": [".csv"]}}]);
        if (r.method === "cancel") return;
        note.textContent = (r.method === "picker" ? "✓ saved " + r.name + " (" + out.nRows + " rows)"
                            : "✓ downloaded " + r.name + " (" + out.nRows + " rows) → Downloads");
      });
    })();

    // --- session save / load (.iface) -----------------------------------------------
    // Captures the full interface state (pins, hides, every filter tickbox, the three
    // range sliders, 2D/3D mode + camera) to a .iface JSON file and restores it on load,
    // so a saved session reproduces exactly what was on screen. file:// can't write
    // silently → showSaveFilePicker when available, else a normal download; load reads a
    // user-picked file via FileReader.
    (function() {
      var saveBtn = document.getElementById("sess-save-btn");
      var loadBtn = document.getElementById("sess-load-btn");
      var fileIn  = document.getElementById("sess-file");
      var note    = document.getElementById("sess-note");
      if (!saveBtn || !loadBtn || !fileIn) return;
      var AXS = ["x", "y", "z"];

      function gather() {
        var s = {version: 1, showPins: showPins, soloPins: soloPins,
                 pinnedGenes: pinnedGenes.slice(), pinnedCompounds: pinnedCompounds.slice(),
                 hiddenGenes: hiddenGenes.slice(), hiddenCompounds: hiddenCompounds.slice(),
                 filters: {plates: Object.assign({}, ticked), activity: Object.assign({}, tickedAct),
                           control: controlOn, contaminant: contaminantOn,
                           depmap: Object.assign({}, tickedDep), confidence: Object.assign({}, tickedConf),
                           lof: Object.assign({}, tickedLof), validationTarget: Object.assign({}, tickedVal),
                           validationCompound: Object.assign({}, tickedCmpVal)}};
        if (els && els.x && els.x.lo) {
          s.ranges = {};
          AXS.forEach(function(a) { if (els[a]) s.ranges[a] = [els[a].lo.value, els[a].hi.value]; });
        }
        var seg2d = document.querySelector("#disp-toggle .seg2d");
        s.mode2d = !!(seg2d && seg2d.classList.contains("active"));
        s.colorMode = COLOR_MODE;
        try {
          var cam = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene.camera;
          if (cam) s.camera = JSON.parse(JSON.stringify(cam));
        } catch (e) {}
        return s;
      }

      // overwrite a ticked-map + sync its checkboxes from a saved {value: bool} object
      function applyGroup(map, el, saved) {
        if (!saved) return;
        Object.keys(saved).forEach(function(k) { map[k] = saved[k]; });
        if (el) Array.prototype.forEach.call(el.querySelectorAll("input[value]"), function(cb) {
          if (Object.prototype.hasOwnProperty.call(saved, cb.value)) cb.checked = !!saved[cb.value];
        });
      }
      // after setting plate leaves, re-derive each date's tri-state parent checkbox
      function refreshPlateParents() {
        Array.prototype.forEach.call(document.querySelectorAll("#pf-boxes .pf-date"), function(d) {
          var kids = d.querySelectorAll(".pf-date-boxes input[value]"), all = kids.length > 0;
          for (var i = 0; i < kids.length; i++) if (!kids[i].checked) { all = false; break; }
          var par = d.querySelector(".pf-date-all"); if (par) par.checked = all;
        });
      }
      function setArr(arr, vals) { arr.length = 0; (vals || []).forEach(function(v) { arr.push(v); }); }

      function apply(s) {
        if (!s || typeof s !== "object") throw new Error("not a session object");
        if (typeof s.showPins === "boolean") showPins = s.showPins;   // before the re-render below
        if (typeof s.soloPins === "boolean") soloPins = s.soloPins;
        setArr(pinnedGenes, s.pinnedGenes); setArr(pinnedCompounds, s.pinnedCompounds);
        setArr(hiddenGenes, s.hiddenGenes); setArr(hiddenCompounds, s.hiddenCompounds);
        applyPinHideHook();                       // rebuild hidden cache + re-render pins/hides (syncs the toggle)
        if (s.ranges && els && els.x) AXS.forEach(function(a) {
          if (s.ranges[a] && els[a]) { els[a].lo.value = s.ranges[a][0]; els[a].hi.value = s.ranges[a][1]; }
        });
        var f = s.filters || {};
        applyGroup(ticked, document.getElementById("pf-boxes"), f.plates); refreshPlateParents();
        syncPlateUIHook();   // validation stem boxes have no value= attr; sync them from `ticked`
        if (typeof s.cmpPlates === "boolean") cmpPl.checked = s.cmpPlates;
        applyGroup(tickedAct, document.getElementById("af-boxes"), f.activity);
        applyGroup(tickedDep, document.getElementById("df-boxes"), f.depmap);
        applyGroup(tickedConf, document.getElementById("cn-boxes"), f.confidence);
        applyGroup(tickedLof, document.getElementById("lf-boxes"), f.lof);
        applyGroup(tickedVal, document.getElementById("vf-boxes"), f.validationTarget);
        applyGroup(tickedCmpVal, document.getElementById("vcf-boxes"), f.validationCompound);
        if (typeof f.control === "boolean") {
          controlOn = f.control; var cb = document.getElementById("control-toggle"); if (cb) cb.checked = controlOn;
        }
        if (typeof f.contaminant === "boolean") {
          contaminantOn = f.contaminant; var cb2 = document.getElementById("contaminant-toggle"); if (cb2) cb2.checked = contaminantOn;
        }
        if (s.colorMode === "V" || s.colorMode === "D") setColorModeHook(s.colorMode);
        if (typeof s.labels === "boolean") setLabelsHook(s.labels);
        if (typeof s.other === "boolean") setOtherHook(s.other);
        syncValLegendFromTicks();                 // restored ticks -> matching V-mode legend keys
        recolor3d();                              // re-run the mask (filters+hidden+ranges) + labels + count
        if (typeof s.mode2d === "boolean") setMode2DHook(s.mode2d);
        if (s.camera) { try { Plotly.relayout(gd, {"scene.camera": s.camera}); } catch (e) {} }
        if (ctDrawn && document.body.classList.contains("tab-cmp")) ctShow();   // the open Compound tab takes the new plates
      }

      function sfname() {
        var d = new Date(), p = function(n) { return (n < 10 ? "0" : "") + n; };
        return "" + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate())
             + "_" + p(d.getHours()) + p(d.getMinutes()) + "_session.iface";
      }
      saveBtn.addEventListener("click", async function() {
        var r = await saveBlob(new Blob([JSON.stringify(gather(), null, 1)], {type: "application/json"}),
          sfname(), [{description: "Interface session", accept: {"application/json": [".iface"]}}]);
        if (r.method === "cancel") return;
        note.textContent = (r.method === "picker" ? "✓ saved " + r.name
                                                  : "✓ downloaded " + r.name + " → Downloads");
      });
      loadBtn.addEventListener("click", function() { fileIn.value = ""; fileIn.click(); });
      fileIn.addEventListener("change", function() {
        var file = fileIn.files && fileIn.files[0];
        if (!file) return;
        var r = new FileReader();
        r.onload = function() {
          try {
            var s = JSON.parse(r.result);
            apply(s);
            var nHid = (s.hiddenGenes || []).length + (s.hiddenCompounds || []).length;
            var nPin = (s.pinnedGenes || []).length + (s.pinnedCompounds || []).length;
            note.textContent = "✓ loaded " + file.name + " (" + nPin + " pinned, " + nHid + " hidden)";
          } catch (e) { note.textContent = "✗ could not load: " + ((e && e.message) || e); }
        };
        r.readAsText(file);
      });
      applySessionHook = apply;   // expose the session-apply for the shareable-hash module below
    })();

    // --- shareable deep-link via URL hash: plates + pinned/hidden genes & compounds -------
    // Reuses the session apply(): a hash is just a partial session in the URL. On load (and on a
    // hash change in an open tab) an incoming hash reproduces the view; the Link button copies the
    // current state as a hash. Plates: #p=… or #Plate=…, entries as in SHOW_PLATE (see linkPlates).
    (function() {
      var linkBtn = document.getElementById("sess-link-btn");
      var note = document.getElementById("sess-note");
      var enc = function(a) { return (a || []).map(encodeURIComponent).join(','); };
      var dec = function(s) { return s ? s.split(',').map(function(x) { return decodeURIComponent(x).trim(); }).filter(Boolean) : []; };

      function buildHash() {
        var on = Object.keys(ticked).filter(function(p) { return ticked[p]; });
        var parts = [];
        if (on.length)              parts.push('p='  + enc(on));
        if (on.length && !cmpPl.checked) parts.push('cp=0');   // the Compound tab "Explorer plates" box is off
        if (pinnedGenes.length)     parts.push('pg=' + enc(pinnedGenes));
        if (pinnedCompounds.length) parts.push('pc=' + enc(pinnedCompounds));
        if (hiddenGenes.length)     parts.push('hg=' + enc(hiddenGenes));
        if (hiddenCompounds.length) parts.push('hc=' + enc(hiddenCompounds));
        if (!showPins)              parts.push('sp=0');   // pins-hidden state (default is shown)
        if (soloPins)               parts.push('so=1');   // solo (only-pinned) view
        if (COLOR_MODE === 'D')     parts.push('cm=D');   // colour by disease area (default is V)
        if (hideOtherLabels !== (window.__LABELS_DEFAULT_ON__ === false)) parts.push('labels=' + !hideOtherLabels);   // eye differs from the config default
        if (valCatShown.rest === false) parts.push('other=false');   // V-mode "other" genes hidden (default is shown)
        return parts.join('&');
      }

      // Plates that one link entry names, by the SHOW_PLATE rule: YYYYMMDD (or YYYY-MM-DD) = the date block
      // (its non-validation plates); validationYYYYMMDD = the validation stems whose earliest plate date it
      // is; validation = all validation plates; any other entry = that plate name, in any case.
      function linkPlates(entry) {
        var dates = window.__PLATE_DATES__ || {}, all = Object.keys(ticked);
        if (/^validation$/i.test(entry.replace(/[\\s+]/g, ''))) return all.filter(isValidationPlate);
        var m = entry.replace(/[\\s+]/g, '').match(/^(validation[-_]?)?(\\d{4})-?(\\d{2})-?(\\d{2})$/i);
        if (!m) return all.filter(function(p) { return p.toUpperCase() === entry.toUpperCase(); });
        var d = m[2] + '-' + m[3] + '-' + m[4], first = {};
        if (!m[1]) return all.filter(function(p) { return !isValidationPlate(p) && dates[p] === d; });
        all.filter(isValidationPlate).forEach(function(p) {   // validation stem -> its earliest plate date
          var st = valStemOf(p);
          if (dates[p] && (!first[st] || dates[p] < first[st])) first[st] = dates[p];
        });
        return all.filter(function(p) { return isValidationPlate(p) && first[valStemOf(p)] === d; });
      }

      function parseHash() {
        var h = (location.hash || '').replace(/^#/, '');
        if (!h) return null;
        var q = {};
        h.split('&').forEach(function(kv) {   // keys ignore case; Plate= / Plates= = p=
          var i = kv.indexOf('='); if (i > 0) q[kv.slice(0, i).toLowerCase().replace(/^plates?$/, 'p')] = kv.slice(i + 1);
        });
        if (!['p', 'pg', 'pc', 'hg', 'hc', 'sp', 'so', 'cm', 'labels', 'other'].some(function(k) { return k in q; })) return null;  // unrecognised -> keep default view
        var keep = function(k, cur) { return k in q ? dec(q[k]) : cur.slice(); };   // a key the link omits keeps its state
        var sess = {pinnedGenes: keep('pg', pinnedGenes), pinnedCompounds: keep('pc', pinnedCompounds),
                    hiddenGenes: keep('hg', hiddenGenes), hiddenCompounds: keep('hc', hiddenCompounds)};
        if ('sp' in q) sess.showPins = q.sp !== '0';
        if ('so' in q) sess.soloPins = q.so === '1';
        if ('cm' in q) sess.colorMode = (q.cm === 'D') ? 'D' : 'V';
        if ('labels' in q) sess.labels = !/^(false|0|off|no)$/i.test(q.labels);   // Labels=false -> eye shut
        if ('other' in q) sess.other = !/^(false|0|off|no)$/i.test(q.other);      // Other=false -> V-mode "other" genes hidden
        if ('p' in q) {   // exact plate view: only the plates the entries name are ticked on
          var want = {}, miss = [];
          dec(q.p).forEach(function(e) {
            var ps = linkPlates(e);
            if (!ps.length) miss.push(e);
            ps.forEach(function(p) { want[p] = 1; });
          });
          if (Object.keys(want).length) {   // nothing matched -> keep the default plates, not an empty view
            var plates = {}; Object.keys(ticked).forEach(function(p) { plates[p] = !!want[p]; });
            sess.filters = {plates: plates};
            sess.cmpPlates = !/^(0|false|off|no)$/i.test(q.cp || '');   // the Compound tab "Explorer plates" box; cp=0 unticks it
          }
          if (note) note.textContent = miss.length ? "link: no plate for " + miss.join(", ") : "";
        }
        return sess;
      }

      if (linkBtn) linkBtn.addEventListener("click", function() {
        history.replaceState(null, "", "#" + buildHash());   // reflect current state in the address bar (no hashchange)
        var url = location.href;
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(url).then(
            function() { if (note) note.textContent = "✓ link copied"; },
            function() { if (note) note.textContent = url; });
        } else if (note) { note.textContent = url; }
      });

      var incoming = parseHash();   // reproduce an incoming deep-link on first load
      if (incoming) applySessionHook(incoming);
      window.addEventListener("hashchange", function() {   // a new link pasted into an open tab
        var s = parseHash(); if (s) applySessionHook(s);
      });
    })();
  });

  // Dev site (config PUBLISH_DEV_URL): the tab title and a tag show DEV; the same build shows no tag in production.
  document.addEventListener("DOMContentLoaded", function() {
    var p = window.__DEV_PATH__;
    if (!p || location.pathname.indexOf(p) !== 0) return;
    document.title = "DEV - " + (document.title || "Serac Px interface");
    var t = document.createElement("div");
    t.id = "ifx-dev"; t.textContent = "DEV"; t.title = "Dev site: not the production interface";
    (document.getElementById("ifx-tabs") || document.body).appendChild(t);
  });

  // Loading screen (_LOADING_INJECT): remove it when the page has loaded and Plotly has drawn nothing
  // for 300 ms (the start-up redraws are done). On "load", so a start-up error cannot keep it shown.
  window.addEventListener("load", function() {
    var el = document.getElementById("px-loading");
    if (!el) return;
    var gd = document.querySelector(".plotly-graph-div"), t;
    function done() {
      if (gd && gd.removeListener) gd.removeListener("plotly_afterplot", wait);
      el.classList.add("done");
      setTimeout(function() { el.remove(); }, 300);
    }
    function wait() { clearTimeout(t); t = setTimeout(done, 300); }
    if (gd && gd.on) gd.on("plotly_afterplot", wait);
    wait();
  });
</script>
'''


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Interactive 3D target browser (generalised axes)
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

# the Compound tab columns of the validation report (px_fbx_glues_report, 2026-12): statuses (YES / IN PROGRESS / NO), texts
REPORT_STATUS_COLUMNS = ('wt', 'ko_1', 'ko_2', 'bind_1', 'bind_2', 'ubi', 'shared')
REPORT_TEXT_COLUMNS = ('next_step', 'comment')


def plot_3d_interface(
    target_df,
    *,
    x_col='R2', y_col='association_score', z_col='ms_score',
    x_label='SAR predictability (R²)',
    y_label='OpenTargets association_score',
    z_label='MS score',
    z_log=False,
    z_clip_upper=None,
    gene_col='gene',
    must_include=(),
    exclude_genes=(),
    top_n_highlight=50,
    min_x_highlight=None,
    min_y_auto=None,
    top_n_hover=5,
    compounds_df=None,
    plate_dates=None,
    plate_defaults=None,
    plate_validation_suffixes=('WT', 'MLN', 'KO'),  # plates ending in these go to a "validation" sub-block, unticked unless plate_defaults lists them
    panels=None,
    return_panels=False,
    volcano_source=None,
    volcano_key='uniquecontrast',
    page_size=5,
    png_dir='data/srb_png',
    thumb_external=False,
    df_raw=None,
    volcano_size_px=350,
    volcano_xlim=(-5.0, 5.0),
    volcano_n_jobs=1,
    compound_meta_df=None,
    compound_meta_icons=None,
    disease_area_colors=None,
    na_area_color='#bbbbbb',
    validation_colors=None,
    color_mode_default='V',
    labels_default_on=True,   # Labels eye toggle starts on; False -> only FBXO31-dependent + pinned genes keep labels
    size_buckets=(6, 8, 10, 12, 15, 20),   # dot px by #compounds a gene is significant in: 1,2,3,4,5,>5
    ring_px=4,   # thickness (px) of the dark ring around each dot (drawn as a larger dot under the fill; gl3d caps marker outlines)
    title='',
    range_sliders=False,
    range_defaults=None,
    z_fit_pad=None,   # with range_sliders: z axis top = the highest shown gene + this part of the z span; None -> all genes
    dev_path=None,    # URL path of the dev site (e.g. '/dev/Px_interface/'): the page shows a DEV tag there only
    compound_table=None,   # Compound tab rows: df (molecule_batch_id, gene, compound + the report columns); None -> an empty table
    silent_df=None,   # Compound tab "-" rows: the experiments of the batches with no hit (Px_interface.silent_experiments + n_genes, smiles); None -> none
    compound_table_columns=('Primary', 'WT', 'KO_1', 'KO_2', 'BIND_1', 'BIND_2', 'UBI', 'SHARED'),   # Compound tab status columns, in order: a REPORT_STATUS_COLUMNS name (any case) from the report, else from the plates
    compound_table_page_size=100,   # Compound tab: rows per page
    hot_targets=None,   # Compound tab Targets toggle: the hot-target genes (any case); none in the page -> no toggle
    ubi_experiments=None,   # Compound tab Ubiquitinomics plots: Px_interface.ubi_experiments rows; None -> no section
    ubi_sites=None,         # their sites (uniqueubicontrast, genes, genes_ptm, logfc, se_coeff, significant)
    ubi_dir=None,           # folder of the plot images + site files (write_ubi_plots); None -> no section
    png_dpi=300,   # Explorer PNG exports (modebar camera, PNG button): pixels per inch, at the on-screen size
    activity_defaults=None,
    activity_no_level=True,   # Compound tab: the "no level" Activity box starts ticked
    control_genes=(),
    control_compounds=(),
    control_default_on=True,   # control-compound tickbox starts checked (controls shown)
    contaminant_compounds=(),
    contaminant_default_on=True,   # contaminant tickbox starts checked (contaminants shown)
    gene_research=None,
    validated_targets=(),
    devalidated_targets=(),
    validated_label='Yes',
    devalidated_label='No',
    validated_compounds=(),
    devalidated_compounds=(),
    compound_validated_label='Yes',
    compound_devalidated_label='No',
    compound_validation_defaults=None,
    depmap_defaults=None,
    conf_defaults=None,
    lof_defaults=None,
    validation_defaults=None,
    volcano_significant=False,
    volcano_sig_col='significant',
    volcano_dir=None,
    volcano_gene_search=False,   # write every gene's position in every volcano (volcano_dir/gpos/) for the volcano gene search
    html_path=None,
    height=900,
    width=1500,
    nb_display=True,
):
    """
    Interactive 3D target browser — the sole renderer for the Px gene interface.

    Interactive shell: hover a target → compound table top-right; click to pin;
    hover a pinned compound → its volcano(s). The three axes are configurable via
    ``x_col`` / ``y_col`` / ``z_col`` so it can plot any
    (R², association_score, ms_score)-style triple.

    Highlights (coloured by ``disease_area``; everything else is a light-grey
    backdrop):
      * the top ``top_n_highlight`` genes closest to the (x↑, y↑, z↑) corner,
      * all genes with ``y_col`` > ``min_y_auto`` (if set),
      * everything in ``must_include`` (bypasses the filters).
    If ``min_x_highlight`` is set, only genes at/above it are eligible for the
    corner-distance and auto-y highlights (a noise-floor gate on the x-axis).

    Graceful degradation: ``disease_area``, the ``top1..topN`` compound columns
    and ``fisher_p`` are all optional. Missing compound
    columns simply disable the hover/pin panel and volcanoes; the 3D scatter
    with hover text always renders.

    The compound panel accepts two input modes:
      * **long-format** ``compounds_df`` (recommended) — one row per
        (gene, compound) with columns ``gene``, ``compound`` (display id),
        ``logfc``, ``smiles``; optionally a ``volcano_key`` column (default name
        ``'uniquecontrast'``; falls back to ``compound`` if absent) that picks
        which volcano to show, and ``sublabel`` (small caption line, e.g.
        plate/conc). ALL of a gene's compounds are kept, sorted by ascending
        ``logfc``, and the panel paginates ``page_size`` at a time (◀ / ▶).
        Volcanoes are sliced from ``volcano_source`` by ``volcano_key``.
      * **wide** ``top1..topN_{compound,logfc,smiles}`` columns on ``target_df``
        (legacy fixed top-N shape) — fixed top-N panel, volcanoes from ``df_raw``.

    :param df target_df: one row per gene. Must contain ``gene_col`` plus the
        three axis columns; optionally ``disease_area`` (colour) and ``fisher_p``.
    :param str x_col, y_col, z_col: column names mapped to the X/Y/Z axes.
    :param str x_label, y_label, z_label: axis titles (also shown in the legend).
    :param bool z_log: render Z on a log axis (and rank in log space).
    :param float z_clip_upper: clip Z to this value for plotting (outliers stay
        but are pulled to the cap); ``None`` = no clipping.
    :param str gene_col: name of the gene-symbol column in ``target_df``.
    :param df compounds_df: long-format compound table (see above). When given,
        it supersedes the wide ``top*`` columns and enables pagination.
    :param df volcano_source: rows the volcanoes are drawn from (needs the
        ``volcano_key`` column plus ``genes``/``logfc``/``pvalue``). For the FBX
        interface this is ``FBX_MEASURE`` keyed by ``uniquecontrast``.
    :param str volcano_key: column in ``volcano_source`` / ``compounds_df`` that
        identifies one volcano (default ``'uniquecontrast'``).
    :param str volcano_sig_col: column of ``volcano_source`` that colours the volcano points (> 0 = a
        coloured point; default ``'significant'``). ``'significant'`` is used if the column is absent.
    :param int page_size: compounds shown per page in the panel (default 5).
    :return: ``(fig, highlighted)`` — the Plotly figure and highlighted-set DataFrame; when
        ``return_panels=True``, a 3-tuple ``(fig, highlighted, panels)`` where ``panels`` is the
        built/loaded compound-panel bundle (cache it and pass back via ``panels=`` to skip the rebuild).
    """
    import io, base64
    import plotly.graph_objects as go
    from rdkit import Chem
    from rdkit.Chem import Draw

    if disease_area_colors is None:
        disease_area_colors = {}
    if validation_colors is None:
        validation_colors = {'dependent':   {'fill': '#B98BD6', 'ring': '#7B2D8E'},
                             'independent': {'fill': '#F2B366', 'ring': '#D07C1A'},
                             'rest':        {'fill': '#B3D4E6', 'ring': '#6BA3C7'},
                             'background': '#CFE3F0'}

    # 0) normalise the gene column to 'gene'
    df = target_df.copy()
    if gene_col != 'gene':
        assert gene_col in df.columns, f'gene_col {gene_col!r} not in target_df'
        df = df.rename(columns={gene_col: 'gene'})

    # 1) filter target_df → plot_df, with must_include bypassing the filters
    required_cols = [x_col, y_col, z_col, 'gene']
    missing = [c for c in required_cols if c not in df.columns]
    assert not missing, f'target_df is missing {missing}'

    plot_df = df.dropna(subset=[x_col, y_col, z_col]).copy()
    n0 = len(plot_df)
    must_set = set(must_include)
    is_must = plot_df['gene'].isin(must_set)
    _excl = plot_df['gene'].isin(exclude_genes)
    dropped_named = plot_df[_excl & ~is_must]
    keep = is_must | ~_excl
    if z_clip_upper is not None:
        keep = keep & (is_must | (plot_df[z_col] <= z_clip_upper))
    dropped_z = plot_df[~keep & ~is_must & ~_excl]
    plot_df = plot_df[keep]

    # Z used for plotting (optionally clipped so an outlier doesn't squash the axis)
    plot_df['_zplot'] = (plot_df[z_col].clip(upper=z_clip_upper)
                         if z_clip_upper is not None else plot_df[z_col])

    print(f'> {len(plot_df):,} / {n0:,} genes after filtering '
          f'(x={x_col}, y={y_col}, z={z_col})')
    if len(dropped_named):
        print(f'  [excluded by name]  {list(dropped_named["gene"])}')
    if z_clip_upper is not None and len(dropped_z):
        print(f'  [excluded {z_col}>{z_clip_upper}]  {len(dropped_z)} genes')

    # 2) corner-distance ranking on normalised (x, y, z) — z optionally in log space
    plot_df['_zrank'] = (np.log10(plot_df[z_col].clip(lower=1e-9))
                         if z_log else plot_df[z_col])

    def _norm01(s):
        rng = s.max() - s.min()
        return (s - s.min()) / rng if rng else s * 0.0
    xn = _norm01(plot_df[x_col])
    yn = _norm01(plot_df[y_col])
    zn = _norm01(plot_df['_zrank'])
    plot_df['_dist'] = np.sqrt((1 - xn) ** 2 + (1 - yn) ** 2 + (1 - zn) ** 2)

    candidates = (plot_df if min_x_highlight is None
                  else plot_df[plot_df[x_col] >= min_x_highlight])
    top_n   = candidates.nsmallest(top_n_highlight, '_dist')
    auto_y  = (candidates[candidates[y_col] > min_y_auto]
               if min_y_auto is not None else candidates.iloc[0:0])
    must    = plot_df[plot_df['gene'].isin(must_set)]
    miss = [g for g in must_include if g not in plot_df['gene'].values]
    if miss:
        print(f'  [warn] must_include not found: {miss}')
    highlighted = pd.concat([top_n, auto_y, must]).drop_duplicates('gene')
    print(f'  [highlight] corner-top-{top_n_highlight}={len(top_n)}, '
          f'{y_col}>{min_y_auto}: {len(auto_y)}, must={len(must)}, '
          f'union={len(highlighted)}'
          + (f' (x floor = {min_x_highlight})' if min_x_highlight is not None else ''))

    # Keep the corner-distance subset — it seeds the slider default ranges so the
    # initial view matches the static highlight you'd otherwise get.
    corner_df = highlighted

    # Slider mode: highlighting is driven client-side by the 3 range sliders, so
    # EVERY plotted gene needs a compound panel (any of them can become in-range).
    # The colour/grey split is recomputed in the browser; here we just make sure
    # panels exist for all of them.
    if range_sliders:
        highlighted = plot_df.copy()
        print(f'  [range_sliders] panels built for all {len(highlighted)} plotted genes')

    # 3) per-gene compound panel -> customdata. Two input modes:
    #      * long-format `compounds_df` (variable length, paginated; volcanoes
    #        from `volcano_source` keyed by `volcano_key`)
    #      * wide `top1..topN_*` columns (fixed top-N; volcanoes from `df_raw`)
    use_long = compounds_df is not None
    have_compounds = use_long or all(f'top{k}_compound' in highlighted.columns
                                     for k in range(1, top_n_hover + 1))
    custom = {}
    tasks = []     # (gene, volcano_key_value, entry_index, plate_index|None) for volcano pass
    _vsrc = None   # frame the volcano pass slices by its 'compound' column
    all_plates = []      # ordered unique plate labels for the client-side filter checkboxes
    all_activities = []  # ordered activity levels (nr_down buckets) for the activity filter
    _thumb_ext = False   # thumbnail path-mode flag (set in the have_compounds block)
    _thumb_rel = 'srb_png'
    # External volcanoes share one long directory prefix; factor it into a single
    # __VOLCANO_BASE__ and store only the per-row filename in the compound blob
    # (prefix × 23k rows was ~2 MB). '' ⇒ embedded mode, JS prepends nothing.
    _volcano_base = ''
    ring_pos = {}   # {volcano filename: [fx, fy, aspect]} for the cross-plate trace line (see render pass)
    stem_trace = {}   # {contrast(vk): {gene: [fx, fy, aspect, isHitHere]}} — hover-any-gene trace across a stem
    image_vk = {}     # {base image filename: vk} from the render pass, for the volcano gene search
    # Precomputed panels (compound blobs + plate/activity lists + thumb/volcano modes) can be
    # passed in to SKIP the expensive build below — the referenced thumbnail/volcano files must
    # already exist on disk (written by the run that produced the panels). Cache via return_panels.
    if have_compounds and panels is not None:
        custom         = panels['custom']
        all_plates     = panels['all_plates']
        all_activities = panels['all_activities']
        _volcano_base  = panels['volcano_base']
        _thumb_ext     = bool(panels['thumb_ext'])
        _thumb_rel     = panels['thumb_rel']
        print(f'> panels: loaded {len(custom):,} gene panels from cache (skipped rebuild)')
        _rp_path = os.path.join(volcano_dir, 'ring_pos.json') if volcano_dir else None
        if _rp_path and os.path.exists(_rp_path):   # trace-line ring positions (rendered by the original run)
            try:
                import json as _json
                with open(_rp_path) as _rf:
                    ring_pos = _json.load(_rf)
            except Exception:
                ring_pos = {}

    if have_compounds and panels is None:
        _stats = {'png': 0, 'rdkit': 0, 'miss': 0}

        # thumbnail mode: 'path' references PNGs copied next to the HTML (lazy <img>,
        # keeps the page tiny); 'b64' inlines them (legacy, FBX). External needs png_dir
        # + html_path. Used compound PNGs are copied to <html_dir>/srb_png/ on demand.
        import shutil
        _thumb_ext = bool(thumb_external) and bool(png_dir) and bool(html_path)
        _thumb_rel = 'srb_png'
        _thumb_copied = set()
        if _thumb_ext:
            _thumb_out = os.path.join(os.path.dirname(os.path.abspath(html_path)), _thumb_rel)
            os.makedirs(_thumb_out, exist_ok=True)

        def _build_thumb(compound, smi, size=(170, 110)):
            # Returns (value, stat_bucket). The filesystem stat / copy / RDKit render
            # lives here and runs once per unique (compound, smi) — the wrapper caches it.
            # PATH mode -> copy the compound PNG next to the HTML, return the compound id
            # (the client builds <img src="srb_png/<id>.png">); '' if no image available.
            if _thumb_ext:
                if isinstance(compound, str) and compound and png_dir:
                    p = os.path.join(png_dir, f'{compound}.png')
                    if os.path.isfile(p):
                        if compound not in _thumb_copied:
                            dst = os.path.join(_thumb_out, f'{compound}.png')
                            # refresh if missing, source newer, or size differs (real PNG superseding a
                            # cached rdkit render — size catches stale renders whose mtime is newer)
                            if (not os.path.exists(dst) or os.path.getmtime(p) > os.path.getmtime(dst)
                                    or os.path.getsize(p) != os.path.getsize(dst)):
                                shutil.copyfile(p, dst)
                            _thumb_copied.add(compound)
                        return compound, 'png'
                    if isinstance(smi, str) and smi:        # render+cache to the thumb dir
                        m = Chem.MolFromSmiles(smi)
                        if m is not None:
                            dst = os.path.join(_thumb_out, f'{compound}.png')
                            if not os.path.exists(dst):
                                Draw.MolToImage(m, size=size).save(dst, format='PNG')
                            return compound, 'rdkit'
                return '', 'miss'
            # B64 mode (legacy): inline the PNG / rdkit render as base64
            if isinstance(compound, str) and compound and png_dir:
                p = os.path.join(png_dir, f'{compound}.png')
                if os.path.isfile(p):
                    with open(p, 'rb') as fh:
                        return base64.b64encode(fh.read()).decode(), 'png'
            if isinstance(smi, str) and smi:
                m = Chem.MolFromSmiles(smi)
                if m is not None:
                    img = Draw.MolToImage(m, size=size)
                    buf = io.BytesIO()
                    img.save(buf, format='PNG')
                    return base64.b64encode(buf.getvalue()).decode(), 'rdkit'
            return '', 'miss'

        # Memoize on (compound, smi): a compound recurs across many genes, so this
        # collapses thousands of repeat filesystem stats / RDKit renders to one per
        # unique compound. Stats stay per-call (identical printed counts) by replaying
        # the cached bucket on every hit.
        _thumb_cache = {}
        def _compound_b64(compound, smi, size=(170, 110)):
            key = (compound, smi)
            hit = _thumb_cache.get(key)
            if hit is None:
                hit = _build_thumb(compound, smi, size)
                _thumb_cache[key] = hit
            value, bucket = hit
            _stats[bucket] += 1
            return value

        # Pre-index compound metadata for O(1) lookup during the per-gene loop.
        meta_index = None
        if compound_meta_df is not None and compound_meta_icons:
            cm0 = len(compound_meta_df)
            cm = compound_meta_df.drop_duplicates('compound', keep='first')
            if len(cm) < cm0:
                print(f'  [warn] compound_meta_df: deduped {cm0 - len(cm):,} duplicate rows')
            meta_index = cm.set_index('compound').to_dict('index')

        def _meta_html(compound_id):
            if not meta_index or not compound_id:
                return ''
            row = meta_index.get(compound_id, {}) or {}
            parts = []
            for col, cfg in compound_meta_icons.items():
                v = row.get(col)
                tooltip = cfg.get('tooltip', col)
                state_map = cfg.get('state_map')
                if state_map is not None:
                    key = (str(v).strip().lower() if pd.notna(v) else None)
                    state = (state_map.get(key) or state_map.get(v)
                             or state_map.get('__default__', {'icon': '❓', 'color': '#bbb'}))
                    parts.append(
                        f'<span title="{tooltip}: {v}" '
                        f'style="color:{state.get("color", "#bbb")};font-weight:600;'
                        f'margin-left:3px;">{state.get("icon", "❓")}</span>')
                    continue
                show_if = cfg.get('show_if', lambda x: pd.notna(x) and bool(x))
                try:
                    ok = show_if(v)
                except Exception:
                    ok = False
                if not ok:
                    continue
                icon  = cfg.get('icon', '•')
                color = cfg.get('color', '#666')
                label = (cfg.get('label', lambda _v: '')(v)
                         if callable(cfg.get('label')) else cfg.get('label', ''))
                parts.append(
                    f'<span title="{tooltip}: {v}" '
                    f'style="color:{color};font-weight:600;margin-left:3px;">'
                    f'{icon}{label}</span>')
            return ''.join(parts)

        def _fmt_fp(v):
            if v is None or pd.isna(v):
                return '—'
            return '< 0.0001' if v < 0.0001 else f'{v:.4f}'

        # Gene-level header meta. Only emit `fisher_p=…` when the column exists
        # (it doesn't for the FBX interface), so the panel header stays clean.
        _has_fp = 'fisher_p' in highlighted.columns
        fp_by_gene = (highlighted.set_index('gene')['fisher_p'].to_dict()
                      if _has_fp else {})

        def _meta_str(gene):
            return f'fisher_p={_fmt_fp(fp_by_gene.get(gene))}' if _has_fp else ''

        if use_long:
            need = {'gene', 'compound', 'logfc', 'smiles'}
            miss_c = need - set(compounds_df.columns)
            assert not miss_c, f'compounds_df missing {miss_c}'
            vkey_col = volcano_key if volcano_key in compounds_df.columns else 'compound'
            has_sub = 'sublabel' in compounds_df.columns
            # plate-aware mode: a `plate` column means one row per (gene, compound,
            # plate). We collapse to one entry per (gene, compound) carrying ALL its
            # plates; the panel JS filters/stacks them per the plate checkboxes.
            plate_aware = 'plate' in compounds_df.columns
            if volcano_source is not None:
                # drop any pre-existing 'compound' so renaming volcano_key -> 'compound'
                # can't create a duplicate column (volcano_source may already carry compound)
                _vsrc = (volcano_source.drop(columns=['compound'], errors='ignore')
                         .rename(columns={volcano_key: 'compound'})
                         if volcano_key != 'compound' else volcano_source)
            cdf = compounds_df[compounds_df['gene'].isin(set(highlighted['gene']))].copy()
            if plate_aware:
                all_plates = sorted(compounds_df['plate'].dropna().astype(str).unique())
                # Optional per-experiment activity level (nr_down bucket). Ordered
                # high→silent for the checkbox panel; only levels present are kept.
                has_act = 'activity' in compounds_df.columns
                has_ng = 'n_genes' in compounds_df.columns   # genes measured in the experiment
                has_mbid = 'molecule_batch_id' in compounds_df.columns  # per-plate batch id
                has_comp = 'is_completion' in compounds_df.columns  # ride-along validation-stem condition (gene not significant here)
                has_ms = 'ms_score' in compounds_df.columns  # per-(gene,compound,plate) MS score for the slider (pl[8])
                has_primary = 'is_primary' in compounds_df.columns  # broad primary-screen volcano attached to a validation stem
                has_tgt = 'is_target' in compounds_df.columns  # validation-target row: a tested gene, not a hit there
                import re as _re_v   # validation-plate matcher: only these rows carry a contrast id (vk) for the trace
                _vp_suf = [str(s).upper() for s in (plate_validation_suffixes or [])]
                _vp_re = _re_v.compile('(' + '|'.join(_vp_suf) + ')$', _re_v.I) if _vp_suf else None
                def _is_valp(p):
                    return bool(_vp_re and pd.notna(p) and _vp_re.search(str(p)))
                if has_act:
                    _ACT_ORDER = ['High (>25)', 'Medium (11-25)', 'Low (2-10)',
                                  'Single (1)', 'Silent']
                    _present = set(compounds_df['activity'].dropna().astype(str))
                    all_activities = ([a for a in _ACT_ORDER if a in _present]
                                      + sorted(_present - set(_ACT_ORDER)))
                # compounds ordered by their strongest (min) logfc; plates within a
                # compound ordered by logfc too.
                cdf['_best'] = cdf.groupby(['gene', 'compound'])['logfc'].transform('min')
                cdf = cdf.sort_values(['gene', '_best', 'compound', 'logfc'],
                                      ascending=True)
                for gene, gdf in tqdm(cdf.groupby('gene', sort=False), total=cdf['gene'].nunique(),
                                      desc='compound panels', unit='gene', mininterval=0.5, ncols=80):
                    entries = [['__META__', '', _meta_str(gene), '', '', '']]
                    for compound, cg in gdf.groupby('compound', sort=False):
                        lab = str(compound)
                        smi = (cg['smiles'].dropna().iloc[0]
                               if cg['smiles'].notna().any() else None)
                        ei = len(entries)
                        plate_rows = []   # per plate: [plate, logfc, volcano, activity, n_genes, mbid, is_completion, vk, ms_score, [fx,fy], is_primary, is_target]
                        # column arrays once per group (avoids a per-row Series from iterrows)
                        _plate = cg['plate'].to_numpy()
                        _logfc = cg['logfc'].to_numpy()
                        _act = cg['activity'].to_numpy() if has_act else None
                        _ng = cg['n_genes'].to_numpy() if has_ng else None
                        _mbid = cg['molecule_batch_id'].to_numpy() if has_mbid else None
                        _comp = cg['is_completion'].to_numpy() if has_comp else None
                        _ms = cg['ms_score'].to_numpy() if has_ms else None
                        _prim = cg['is_primary'].to_numpy() if has_primary else None
                        _tgt = cg['is_target'].to_numpy() if has_tgt else None
                        _vk = cg[vkey_col].to_numpy()
                        for pi in range(len(cg)):
                            lf = _logfc[pi]
                            plate_rows.append([
                                str(_plate[pi]),
                                f"{lf:.2f}" if pd.notna(lf) else '',
                                '',   # volcano b64/path filled in the render pass below
                                (str(_act[pi]) if has_act and pd.notna(_act[pi]) else ''),
                                (str(int(_ng[pi])) if has_ng and pd.notna(_ng[pi]) else ''),
                                (str(_mbid[pi]) if has_mbid and pd.notna(_mbid[pi]) else ''),
                                (1 if has_comp and bool(_comp[pi]) else 0),
                                (str(_vk[pi]) if ((_is_valp(_plate[pi]) or (has_primary and bool(_prim[pi]))) and pd.notna(_vk[pi])) else ''),  # contrast id — validation + primary-screen rows carry it for the trace
                                (round(float(_ms[pi]), 3) if (has_ms and pd.notna(_ms[pi])) else None),  # per-compound MS score (pl[8]); null on completion rows
                                None,   # pl[9] = [fx, fy] focal-gene ring position on the shared base (filled in the render pass)
                                (1 if has_primary and bool(_prim[pi]) else 0),   # pl[10] = primary-screen row -> leading cell of the stem client-side
                                (1 if has_tgt and bool(_tgt[pi]) else 0),   # pl[11] = validation-target row -> opens its stem client-side
                            ])
                            vk = _vk[pi]
                            if pd.notna(vk):
                                tasks.append((gene, vk, ei, pi))
                        entries.append([
                            lab,
                            _compound_b64(lab or None, smi),
                            f"{cg['logfc'].min():.2f}",
                            plate_rows,
                            _meta_html(lab),
                            '',
                        ])
                    custom[gene] = entries
                # Compound tab "-" rows: one entry per batch with no hit; its plate rows sit under the Silent box
                if silent_df is not None and len(silent_df):
                    entries = [['__META__', '', '', '', '', '']]
                    for (mb, compound), sg in silent_df.groupby(['molecule_batch_id', 'compound'], dropna=False):
                        tasks.extend(('-', vk, len(entries), pi) for pi, vk in enumerate(sg[vkey_col]))
                        rows = [[str(r.plate), '', '', 'Silent', str(int(r.n_genes)) if pd.notna(r.n_genes) else '',
                                 '' if pd.isna(mb) else str(mb), 0, '', None, None, 0, 0] for r in sg.itertuples(index=False)]
                        smi = sg['smiles'].dropna().iloc[0] if sg['smiles'].notna().any() else None
                        entries.append([str(compound), _compound_b64(str(compound), smi), '', rows, _meta_html(str(compound)), ''])
                    custom['-'] = entries
                    print(f'> Compound tab: {len(entries) - 1:,} "-" rows (batches with no hit), {len(silent_df):,} volcanoes')
            else:
                # one entry per (gene, compound), single volcano, no plate filter
                cdf = cdf.sort_values(['gene', 'logfc'], ascending=[True, True])
                for gene, grp in tqdm(cdf.groupby('gene', sort=False), total=cdf['gene'].nunique(),
                                      desc='compound panels', unit='gene', mininterval=0.5, ncols=80):
                    entries = [['__META__', '', _meta_str(gene), '', '', '']]
                    for _, r in grp.iterrows():
                        lab = str(r['compound']) if pd.notna(r['compound']) else ''
                        sub = (str(r['sublabel']) if has_sub and pd.notna(r.get('sublabel'))
                               else '')
                        entries.append([
                            lab,
                            _compound_b64(lab or None,
                                          r['smiles'] if pd.notna(r['smiles']) else None),
                            f"{r['logfc']:.2f}" if pd.notna(r['logfc']) else '',
                            '',
                            _meta_html(lab),
                            sub,
                        ])
                        vk = r[vkey_col]
                        if pd.notna(vk):
                            tasks.append((gene, vk, len(entries) - 1, None))
                    custom[gene] = entries
            # Highlighted genes with no associated compound still need a (meta-only)
            # customdata slot so the figure's `customdata=[custom[g] ...]` never KeyErrors.
            for g in highlighted['gene']:
                if g not in custom:
                    custom[g] = [['__META__', '', _meta_str(g), '', '', '']]
            print(f'> long-format panel: '
                  f'{sum(len(v) - 1 for v in custom.values()):,} compound entries '
                  f'across {sum(len(v) > 1 for v in custom.values())} genes '
                  f'with compounds (page_size={page_size}'
                  + (f', {len(all_plates)} plates' if plate_aware else '') + ')')
        else:
            _vsrc = df_raw
            for _, row in highlighted.iterrows():
                gene = row['gene']
                entries = [['__META__', '', _meta_str(gene), '', '', '']]
                for k in range(1, top_n_hover + 1):
                    c = row.get(f'top{k}_compound')
                    s = row.get(f'top{k}_smiles')
                    l = row.get(f'top{k}_logfc')
                    c_str = str(c) if pd.notna(c) else ''
                    entries.append([
                        c_str,
                        _compound_b64(c if pd.notna(c) else None,
                                      s if pd.notna(s) else None),
                        f'{l:.2f}' if pd.notna(l) else '',
                        '',
                        _meta_html(c_str),
                        '',
                    ])
                    if c_str:
                        tasks.append((gene, c_str, len(entries) - 1, None))
                custom[gene] = entries

        n_thumbs = _stats['png'] + _stats['rdkit']
        print(f'> built {n_thumbs:,} structure thumbnails across {len(custom)} genes '
              f'(png={_stats["png"]}, rdkit={_stats["rdkit"]}, missing={_stats["miss"]})')

        # Fill a rendered volcano into the right customdata slot. plate_idx is
        # None for single-volcano entries (slot 3 is the b64 string) or an int
        # for plate-aware entries (slot 3 is a list of [plate, logfc, b64]).
        def _set_volcano(g, ei, plate_idx, b64):
            if plate_idx is None:
                custom[g][ei][3] = b64
            else:
                custom[g][ei][3][plate_idx][2] = b64

        # Set the focal-gene ring position (pl[9] = [fx, fy]) for a plate-aware entry so
        # the client can draw the ring on the shared per-experiment base. No-op for
        # single-volcano entries (they carry a baked overlay).
        def _set_ringpos(g, ei, plate_idx, pos):
            if plate_idx is not None:
                custom[g][ei][3][plate_idx][9] = pos

        # 3b) per-(gene, compound[, plate]) volcanoes from `_vsrc`, keyed by the
        #     volcano-key value carried in `tasks`. If `volcano_dir` is set (and
        #     we're writing HTML), PNGs are cached to that folder and referenced by
        #     relative path (lazy-loaded, tiny HTML, cached re-runs skip rendering);
        #     otherwise they're embedded as base64 in the customdata.
        if _vsrc is not None and tasks:
            # Volcanoes: interactive SVG (rasterised grey cloud + vector significant points with
            # <title> tooltips) shown via <object>; PNG via <img> for the non-significant fallback.
            _scol = volcano_sig_col if volcano_sig_col in _vsrc.columns else 'significant'
            _sig = bool(volcano_significant) and (_scol in _vsrc.columns)
            _external = bool(volcano_dir) and bool(html_path)
            if _sig and _external:
                import json as _json
                os.makedirs(volcano_dir, exist_ok=True)
                _rel = os.path.relpath(
                    volcano_dir, os.path.dirname(os.path.abspath(html_path))).replace(os.sep, '/')
                _volcano_base = _rel   # emitted once; rows store only the base filename
                _ext = '.svg'

                # shared y-max per validation stem (WT/MLN/KO/BIND + primary) -> those volcanoes
                # render on one scale. Only the scaled-up ones get an override (+ a new cache name).
                stem_ymax = _stem_shared_ymax(compounds_df, _vsrc, plate_validation_suffixes)
                if stem_ymax:
                    print(f'> shared y-max on {len(stem_ymax):,} validation-stem volcano(es)')

                # the data hash in the filename: a data change renders the volcano again
                vhash = _volcano_data_hash(_vsrc, {str(vk) for (_g, vk, _e, _p) in tasks}, sig_col=_scol)

                def _bfname(vk):
                    return _volcano_base_cache_fname(vk, volcano_xlim, volcano_size_px, _ext,
                                                     ymax=stem_ymax.get(str(vk)), data=vhash.get(str(vk)))

                # persisted focal-gene ring positions {vk: {gene: [fx, fy]}} so a rebuild whose base
                # images are already cached can fill pl[9] without re-rendering the base.
                _pos_path = os.path.join(volcano_dir, 'positions.json')
                positions = {}
                if os.path.exists(_pos_path):
                    try:
                        with open(_pos_path) as _pf:
                            positions = _json.load(_pf)
                    except Exception:
                        positions = {}

                # one base per experiment (vk); many (gene, plate) cells share it
                task_vks = {}
                for (g, vk, ei, pi) in tasks:
                    task_vks.setdefault(str(vk), []).append((str(g), ei, pi))
                _focal = {vk: {g for (g, _e, _p) in lst} for vk, lst in task_vks.items()}
                _existing = set(os.listdir(volcano_dir))
                # A vk needs (re)rendering if its base image is missing, we lack its positions, OR its
                # focal set grew beyond the cached positions — e.g. primary-screen genes newly attached
                # to an already-cached base. Without the last check those genes would never get a ring
                # position (the base is skipped as "cached") and their location wouldn't show.
                render_vks = [vk for vk in task_vks
                              if _bfname(vk) not in _existing or vk not in positions
                              or not _focal[vk].issubset(positions.get(vk, {}))]
                n_bases, n_render = len(task_vks), len(render_vks)
                n_cached = n_bases - n_render
                written_ok = set()
                if n_render:
                    import contextlib
                    import joblib as _joblib
                    from joblib import Parallel, delayed
                    from concurrent.futures import ThreadPoolExecutor

                    @contextlib.contextmanager
                    def _tqdm_joblib(pbar):
                        class _Cb(_joblib.parallel.BatchCompletionCallBack):
                            def __call__(self, *a, **kw):
                                pbar.update(n=self.batch_size)
                                return super().__call__(*a, **kw)
                        prev = _joblib.parallel.BatchCompletionCallBack
                        _joblib.parallel.BatchCompletionCallBack = _Cb
                        try:
                            yield pbar
                        finally:
                            _joblib.parallel.BatchCompletionCallBack = prev
                            pbar.close()

                    _cols = ['compound', 'genes', 'logfc', 'pvalue', _scol]
                    sub_cache = {c: g for c, g in
                                 _vsrc.loc[_vsrc['compound'].isin(render_vks), _cols]
                                 .rename(columns={_scol: 'significant'}).dropna()
                                 .groupby('compound', sort=False)}
                    _empty = _vsrc.iloc[0:0][_cols].rename(columns={_scol: 'significant'})
                    print(f'> rendering {n_render:,} base volcanoes (one per experiment) for '
                          f'{len(tasks):,} (gene,plate) cells on {volcano_n_jobs} workers '
                          f'({n_cached:,} cached) [significant SVG]...', flush=True)

                    if volcano_n_jobs == 1:
                        base_res = [_volcano_base_worker(
                            (vk, sub_cache.get(vk, _empty), volcano_size_px,
                             volcano_xlim[0], volcano_xlim[1], _focal.get(vk), stem_ymax.get(str(vk))))
                            for vk in tqdm(render_vks, desc='volcano bases', unit='vol',
                                           mininterval=0.5, ncols=80)]
                    else:
                        pbar = tqdm(total=n_render, desc='volcano bases', unit='vol',
                                    mininterval=0.5, ncols=80)
                        with _tqdm_joblib(pbar):
                            # dispatch the module-level worker with each per-experiment subframe as an
                            # EXPLICIT arg (evaluated here in the parent). Do NOT wrap in a closure over
                            # `sub_cache` — loky would pickle the whole ~meas-sized dict to every worker,
                            # exploding RAM/swap and stalling the render at seconds-per-volcano.
                            base_res = Parallel(n_jobs=volcano_n_jobs, backend='loky')(
                                delayed(_volcano_base_worker)(
                                    (vk, sub_cache.get(vk, _empty), volcano_size_px,
                                     volcano_xlim[0], volcano_xlim[1], _focal.get(vk), stem_ymax.get(str(vk))))
                                for vk in render_vks)
                    import gc as _gc
                    del sub_cache; _gc.collect()   # ~meas-sized; not needed once the bases are rendered

                    # write base files (I/O-bound on /mnt/c -> thread pool) + record ring positions
                    def _write_base(item):
                        vk, svg, geom = item
                        if not svg:
                            return (vk, False, {})
                        try:
                            with open(os.path.join(volcano_dir, _bfname(vk)), 'w', encoding='utf-8') as _fh:
                                _fh.write(svg)
                        except Exception:
                            return (vk, False, {})
                        # record EVERY focal gene — measured -> [fx,fy]; not measured here -> None — so the
                        # render_vks subset check terminates (a focal gene absent from the experiment stays
                        # a key, else its vk would re-render on every build).
                        pos = {}
                        for _g in _focal.get(vk, ()):
                            _fr = _ring_frac(geom, _g)
                            pos[_g] = [round(_fr[0], 4), round(_fr[1], 4)] if _fr else None
                        return (vk, True, pos)
                    _ow = min(64, max(1, volcano_n_jobs) * 2)
                    with ThreadPoolExecutor(max_workers=_ow) as _ex:
                        for vk, ok, pos in _ex.map(_write_base, base_res):
                            if ok:
                                positions[vk] = pos
                                written_ok.add(vk)
                    try:
                        with open(_pos_path, 'w') as _pf:
                            _json.dump(positions, _pf)
                    except Exception as _e:
                        print(f'  [warn] could not write positions.json: {_e}')

                # fill each plate-row: shared base filename (pl[2]) + focal-gene ring position (pl[9])
                _have_base = written_ok | {vk for vk in task_vks if _bfname(vk) in _existing}
                image_vk = {_bfname(vk): str(vk) for vk in task_vks if vk in _have_base}
                for vk, lst in task_vks.items():
                    _bfn = _bfname(vk)
                    _pmap = positions.get(vk, {})
                    for (g, ei, pi) in lst:
                        _set_volcano(g, ei, pi, _bfn if vk in _have_base else '')
                        _set_ringpos(g, ei, pi, _pmap.get(g))
                print(f'> volcanoes: {n_cached:,} cached, {n_render:,} base(s) rendered '
                      f'-> {volcano_dir}  ({len(tasks):,} cells share {n_bases:,} bases)')
            else:
                _ext = '.svg' if _sig else '.png'
                # ring_pos[filename] = [fx, fy, aspect]: the target gene's ring centre as a
                # fraction of each volcano image; feeds stem_trace (injected as __STEM_TRACE__) so the
                # interface draws the cross-plate trace line without reading the SVG DOM (blocked under file://).
                import json as _json
                ring_pos = {}
                _ring_pos_path = os.path.join(volcano_dir, 'ring_pos.json') if _external else None
                if _ring_pos_path and os.path.exists(_ring_pos_path):
                    try:
                        with open(_ring_pos_path) as _rf:
                            ring_pos = _json.load(_rf)
                    except Exception:
                        ring_pos = {}
                if _external:
                    os.makedirs(volcano_dir, exist_ok=True)
                    _rel = os.path.relpath(
                        volcano_dir, os.path.dirname(os.path.abspath(html_path))).replace(os.sep, '/')
                    _volcano_base = _rel   # emitted once; rows store only the filename

                    def _vfname(g, vk, version=''):
                        return _volcano_cache_fname(g, vk, volcano_xlim, volcano_size_px, _ext, version=version)

                    # Cache salt: 'g2' marks the fixed-geometry base+overlay render (bumped from
                    # the old tight-bbox baked-ring images so they regenerate uniformly). Validation
                    # plates get 'g2v' — a distinct name — since only they carry the trace-line ring_pos.
                    import re as _re
                    _vsuf = [str(s).upper() for s in (plate_validation_suffixes or [])]
                    _vplate_re = _re.compile('(' + '|'.join(_vsuf) + ')$', _re.I) if _vsuf else None

                    def _task_plate(g, ei, pi):
                        if pi is None:
                            return None
                        try:
                            _slot = custom[g][ei][3]
                            return _slot[pi][0] if isinstance(_slot, list) else None
                        except Exception:
                            return None

                    def _is_val_task(g, ei, pi):
                        _p = _task_plate(g, ei, pi)
                        return bool(_vplate_re and _p and _vplate_re.search(str(_p)))

                    # cache hits: file already on disk -> reference it, skip render. List the
                    # dir ONCE and test membership in memory — an os.path.exists per task is
                    # ~26k stat calls, painfully slow on a Dropbox/networked mount (/mnt/c).
                    _existing = set(os.listdir(volcano_dir))
                    _val_fns = set()   # validation-plate volcano filenames (only these carry ring_pos)
                    render = []
                    for (g, vk, ei, pi) in tqdm(tasks, desc='volcano cache scan',
                                                unit='task', mininterval=0.5, ncols=80):
                        _isval = _is_val_task(g, ei, pi)
                        fn_ = _vfname(g, vk, 'g2v' if _isval else 'g2')
                        if _isval:
                            _val_fns.add(fn_)
                        if fn_ in _existing:
                            _set_volcano(g, ei, pi, fn_)   # base prepended client-side
                        else:
                            render.append((g, vk, ei, pi, fn_))
                    n_cached = len(tasks) - len(render)
                else:
                    render = [(g, vk, ei, pi, None) for (g, vk, ei, pi) in tasks]
                    n_cached = 0

                def _store(g, ei, pi, fn_, content, fx=None, fy=None, aspect=None):
                    # content = SVG text (_sig) or base64 PNG. External: write the file
                    # and store its relative path; embedded: store an inline value
                    # (data-URI SVG, or raw base64 PNG). '' on failure.
                    if not content:
                        _set_volcano(g, ei, pi, '')
                        return
                    if _external and fx is not None and fy is not None and fn_ in _val_fns:
                        ring_pos[fn_] = [round(fx, 4), round(fy, 4), round(aspect or 1.0, 4)]
                    if _external:
                        mode_ = 'w' if _sig else 'wb'
                        data_ = content if _sig else base64.b64decode(content)
                        with open(os.path.join(volcano_dir, fn_), mode_,
                                  **({'encoding': 'utf-8'} if _sig else {})) as _fh:
                            _fh.write(data_)
                        _set_volcano(g, ei, pi, fn_)   # base prepended client-side
                    elif _sig:
                        _set_volcano(g, ei, pi, 'data:image/svg+xml;base64,'
                                     + base64.b64encode(content.encode()).decode())
                    else:
                        _set_volcano(g, ei, pi, content)

                import contextlib
                import joblib as _joblib
                from joblib import Parallel, delayed

                @contextlib.contextmanager
                def _tqdm_joblib(pbar):
                    class _Cb(_joblib.parallel.BatchCompletionCallBack):
                        def __call__(self, *a, **kw):
                            pbar.update(n=self.batch_size)
                            return super().__call__(*a, **kw)
                    prev = _joblib.parallel.BatchCompletionCallBack
                    _joblib.parallel.BatchCompletionCallBack = _Cb
                    try:
                        yield pbar
                    finally:
                        _joblib.parallel.BatchCompletionCallBack = prev
                        pbar.close()

                n_render = len(render)
                if n_render == 0:
                    pass
                elif _sig:
                    # Dedup: the base volcano (grey cloud + sig points + axes) depends only on
                    # the experiment (vk), not the focal gene — render it ONCE per unique vk, then
                    # overlay each focal gene's ring+label cheaply via string injection.
                    unique_keys = sorted({vk for _, vk, _, _, _ in render})
                    # focal genes per experiment — the only genes _apply_ring looks up, so the base's
                    # geom['xy'] keeps just these (not all ~10k measured genes) -> far smaller base_by_vk.
                    from collections import defaultdict as _dd
                    focal_by_vk = _dd(set)
                    for _g, _vk, _, _, _ in render:
                        focal_by_vk[_vk].add(_g)
                    # per-experiment slices to ship to workers; don't bind the full slice (avoid a
                    # second ~meas-sized frame resident alongside sub_cache during the render).
                    sub_cache = {c: g for c, g in
                                 _vsrc.loc[_vsrc['compound'].isin(unique_keys),
                                           ['compound', 'genes', 'logfc', 'pvalue', _scol]]
                                 .rename(columns={_scol: 'significant'})
                                 .dropna().groupby('compound', sort=False)}
                    _empty = (_vsrc.iloc[0:0][['compound', 'genes', 'logfc', 'pvalue', _scol]]
                              .rename(columns={_scol: 'significant'}))
                    print(f'> rendering {len(unique_keys):,} unique volcanoes for {n_render:,} '
                          f'(gene,plate) cells on {volcano_n_jobs} workers'
                          + (f' ({n_cached:,} cached)' if _external else '')
                          + ' [significant SVG]...', flush=True)
                    base_by_vk = {}
                    if volcano_n_jobs == 1:
                        for vk in tqdm(unique_keys, desc='volcano bases', unit='vol',
                                       mininterval=0.5, ncols=80):
                            _, svg, geom = _volcano_base_worker(
                                (vk, sub_cache.get(vk, _empty), volcano_size_px,
                                 volcano_xlim[0], volcano_xlim[1], focal_by_vk.get(vk)))
                            base_by_vk[vk] = (svg, geom)
                    else:
                        pbar = tqdm(total=len(unique_keys), desc='volcano bases', unit='vol',
                                    mininterval=0.5, ncols=80)
                        with _tqdm_joblib(pbar):
                            base_res = Parallel(n_jobs=volcano_n_jobs, backend='loky')(
                                delayed(_volcano_base_worker)(
                                    (vk, sub_cache.get(vk, _empty), volcano_size_px,
                                     volcano_xlim[0], volcano_xlim[1], focal_by_vk.get(vk)))
                                for vk in unique_keys)
                        base_by_vk = {vk: (svg, geom) for vk, svg, geom in base_res}
                    import gc as _gc
                    del sub_cache; _gc.collect()   # ~meas-sized; not needed once the bases are rendered
                    # Fan out: overlay each focal gene's ring on the shared base, then write. The
                    # overlay is microseconds; the real cost is writing ~N small SVGs (each open+write
                    # is a ~25ms round-trip on a /mnt/c 9p mount). File writes release the GIL, so a
                    # THREAD pool overlaps that I/O across many in-flight writes (no IPC — threads share
                    # the in-memory bases). The custom/ring_pos mutation stays on the main thread.
                    from concurrent.futures import ThreadPoolExecutor

                    def _overlay_one(task):
                        g, vk, ei, pi, fn_ = task
                        svg, geom = base_by_vk.get(vk, ('', None))
                        if not svg:
                            return (g, ei, pi, fn_, '', None, None, None, False)
                        content, fx, fy, asp = _apply_ring(svg, geom, g, return_pos=True)
                        wrote = False
                        if content and _external:
                            try:
                                with open(os.path.join(volcano_dir, fn_), 'w', encoding='utf-8') as _fh:
                                    _fh.write(content)
                                wrote = True
                            except Exception:
                                wrote = False
                        return (g, ei, pi, fn_, content, fx, fy, asp, wrote)

                    _ow = min(64, max(1, volcano_n_jobs) * 2) if _external else 1
                    with ThreadPoolExecutor(max_workers=_ow) as _ex:
                        for g, ei, pi, fn_, content, _fx, _fy, _asp, wrote in tqdm(
                                _ex.map(_overlay_one, render), total=n_render,
                                desc='volcano overlay', unit='cmp', mininterval=0.5, ncols=80):
                            if not content:
                                _set_volcano(g, ei, pi, '')
                            elif _external:
                                _set_volcano(g, ei, pi, fn_ if wrote else '')
                                if wrote and fn_ in _val_fns and _fx is not None and _fy is not None:
                                    ring_pos[fn_] = [round(_fx, 4), round(_fy, 4), round(_asp or 1.0, 4)]
                            else:
                                _store(g, ei, pi, fn_, content, _fx, _fy, _asp)   # embedded (no file)
                elif volcano_n_jobs == 1:
                    import matplotlib.pyplot as plt
                    pbar = tqdm(total=n_render, desc='volcanoes', unit='cmp', mininterval=0.5, ncols=80)
                    for g, vk, ei, pi, fn_ in render:
                        try:
                            fig_v, ax_v = plt.subplots(
                                figsize=(volcano_size_px / 100, volcano_size_px / 100), dpi=100)
                            try:
                                plot_volcano(_vsrc, vk, g,
                                             xmin=volcano_xlim[0], xmax=volcano_xlim[1],
                                             ax=ax_v, title='')
                                buf = io.BytesIO()
                                fig_v.savefig(buf, format='PNG', bbox_inches='tight')
                                content = base64.b64encode(buf.getvalue()).decode()
                            finally:
                                plt.close(fig_v)
                        except Exception as e:
                            tqdm.write(f'  [warn] volcano failed {g}/{vk}: {e}')
                            content = ''
                        _store(g, ei, pi, fn_, content)
                        pbar.update(1)
                    pbar.close()
                else:
                    unique_keys = sorted({vk for _, vk, _, _, _ in render})
                    _filt = _vsrc.loc[_vsrc['compound'].isin(unique_keys),
                                      ['compound', 'genes', 'logfc', 'pvalue']].dropna()
                    sub_cache = {c: g for c, g in _filt.groupby('compound', sort=False)}
                    _empty = _filt.iloc[0:0]
                    print(f'> rendering {n_render:,} volcanoes on {volcano_n_jobs} workers'
                          + (f' ({n_cached:,} cached)' if _external else '') + '...', flush=True)
                    pbar = tqdm(total=n_render, desc='volcanoes', unit='cmp', mininterval=0.5, ncols=80)
                    with _tqdm_joblib(pbar):
                        results = Parallel(n_jobs=volcano_n_jobs, backend='loky')(
                            delayed(_volcano_render_worker)(
                                (g, vk, sub_cache.get(vk, _empty), volcano_size_px,
                                 volcano_xlim[0], volcano_xlim[1], False, True))
                            for g, vk, _, _, _ in render)
                    for (g, vk, ei, pi, fn_), res in zip(render, results):
                        content = res[0] if isinstance(res, tuple) else res
                        _store(g, ei, pi, fn_, content)
                print(f'> volcanoes: {n_cached:,} cached, {n_render:,} rendered'
                      + (' [interactive SVG]' if _sig else '')
                      + (f' -> {volcano_dir}' if _external else ' (embedded)'))
                if _ring_pos_path:   # persist ring centres so cached re-runs keep the trace-line positions
                    try:
                        with open(_ring_pos_path, 'w') as _rf:
                            _json.dump(ring_pos, _rf)
                    except Exception as _e:
                        print(f'  [warn] could not write ring_pos.json: {_e}')
        elif _vsrc is None:
            print('> no volcano source (pass df_raw or volcano_source) — volcanoes disabled')
    else:
        print('> no compound panel (provide compounds_df or top1..topN columns) — '
              'scatter + hover text only')

    # stem_trace[vk][gene] = [fx, fy, aspect, isHit]: each validation plate-row's focal-gene ring
    # position (pl[9]) on the shared base, for the cross-plate hover trace. Read straight from
    # `custom` so it works on both the fresh render AND the panels-cache path (pl[9] is persisted
    # in panels.json). isHit=1 => a significant point here (hoverable); 0 => a ride-along row.
    if have_compounds:
        for g, entries in custom.items():
            for entry in entries:
                if not (isinstance(entry, list) and entry and entry[0] != '__META__'
                        and len(entry) > 3 and isinstance(entry[3], list)):
                    continue
                for _row in entry[3]:
                    if not (isinstance(_row, list) and len(_row) > 9 and _row[7] and _row[9]):
                        continue   # validation + primary-screen rows (contrast id at 7, ring pos at 9)
                    _hit = 0 if (len(_row) > 6 and _row[6]) else 1
                    stem_trace.setdefault(str(_row[7]), {})[str(g)] = [_row[9][0], _row[9][1], 1.0, _hit]
        if stem_trace:
            print(f'> stem trace: {sum(len(v) for v in stem_trace.values()):,} gene positions '
                  f'across {len(stem_trace):,} validation contrasts')
    # volcano gene search (2026-11-04): every measured gene's position in each volcano image of the page, on
    # both paths. A cached panel build has no render pass, so image_vk.json (or the render names) maps the images.
    vpos = None
    if (volcano_gene_search and have_compounds and _volcano_base and volcano_dir and volcano_significant
            and volcano_source is not None):
        import json as _json
        if _vsrc is None:
            _vsrc = (volcano_source.drop(columns=['compound'], errors='ignore')
                     .rename(columns={volcano_key: 'compound'}) if volcano_key != 'compound' else volcano_source)
        _scol = volcano_sig_col if volcano_sig_col in _vsrc.columns else 'significant'
        _ymx = _stem_shared_ymax(compounds_df, _vsrc, plate_validation_suffixes)
        _files = {r[2] for es in custom.values() for e in es
                  if isinstance(e, list) and len(e) > 3 and isinstance(e[3], list) for r in e[3] if r[2]}
        _ivk_path = os.path.join(volcano_dir, 'image_vk.json')
        if not _files <= set(image_vk) and os.path.exists(_ivk_path):
            with open(_ivk_path) as _fh:
                image_vk = _json.load(_fh)
        if not _files <= set(image_vk):
            _ucs = compounds_df[volcano_key] if silent_df is None else pd.concat([compounds_df[volcano_key], silent_df[volcano_key]])
            image_vk = _volcano_image_vk(_ucs.dropna(), _vsrc, sig_col=_scol,
                                         xlim=volcano_xlim, size_px=volcano_size_px, stem_ymax=_ymx)
        with open(_ivk_path, 'w') as _fh:
            _json.dump(image_vk, _fh)
        vpos = _write_volcano_gene_files(volcano_dir, _vsrc, {f: image_vk[f] for f in _files if f in image_vk},
                                         sig_col=_scol, xlim=volcano_xlim, stem_ymax=_ymx)
    # Compound tab Ubiquitinomics plots (2026-12-02): one image + one site file per experiment; the genes that only
    # these plots hold join the volcano gene search
    ubi = None
    if ubi_experiments is not None and len(ubi_experiments) and ubi_dir and html_path:
        ubi = write_ubi_plots(ubi_experiments, ubi_sites, ubi_dir, os.path.dirname(os.path.abspath(html_path)),
                              size_px=volcano_size_px)
        ubi['genes'] = sorted(set(ubi['genes']) - set(vpos['genes'])) if vpos else []
    # gene → marker size (px) by how many DISTINCT compounds the gene is a significant hit
    # in — a grand total across all plates/activities, so it's a fixed per-gene property, NOT
    # filter-reactive. Counts 1..N-1 and >N-1 map to size_buckets; a gene with 0 hits (rare,
    # meta-only) falls to the smallest bucket but is masked out of the view anyway.
    _sb = [int(s) for s in size_buckets]
    assert _sb, 'size_buckets must be non-empty'

    def _sig_count(entries):
        n = 0
        for e in entries[1:]:                       # entries[0] = __META__
            pr = e[3]
            if not isinstance(pr, list):
                n += 1                              # single-volcano entry (a real hit)
            elif any(not (len(row) > 6 and row[6]) for row in pr):
                n += 1                              # ≥1 non-completion (real hit) plate-row
        return n
    gene_size = {str(g): _sb[min(max(_sig_count(e), 1), len(_sb)) - 1]
                 for g, e in custom.items()}

    # bundle the (built or loaded) panel data so callers can cache + replay it (return_panels)
    _panels_out = ({'custom': custom, 'all_plates': list(all_plates),
                    'all_activities': list(all_activities), 'volcano_base': _volcano_base,
                    'thumb_ext': bool(_thumb_ext), 'thumb_rel': _thumb_rel}
                   if have_compounds else None)

    # 4) build figure
    def _hover_text(d):
        areas = (d['disease_area'].fillna('—') if 'disease_area' in d.columns
                 else pd.Series(['—'] * len(d), index=d.index))
        # the source of the z value (e.g. 'validation'), when the frame has one
        srcs = (d['ms_source'].fillna('').map(lambda s: f' ({s})' if s else '') if 'ms_source' in d.columns
                else pd.Series([''] * len(d), index=d.index))
        return [
            f'<b>{g}</b><br>{x_label}={xx:.3f}<br>{y_label}={yy:.3f}<br>'
            f'{z_label}={zz:.3f}{s}<br>area={a}'
            for g, xx, yy, zz, s, a in zip(
                d['gene'], d[x_col], d[y_col], d[z_col], srcs, areas)
        ]

    fig = go.Figure()
    # Invisible backdrop of ALL genes. opacity=0 hides it visually, but the trace stays
    # visible=True so its full-extent points still define the scene's autorange — that's
    # what keeps the coloured dots anchored in place as the sliders filter them in/out.
    # Hover + legend are off and the (now unused) full-genome hover text is dropped.
    fig.add_trace(go.Scatter3d(
        x=plot_df[x_col], y=plot_df[y_col], z=plot_df['_zplot'],
        mode='markers',
        marker=dict(size=3, color='lightgrey', opacity=0, line=dict(width=0)),
        name=f'all ({len(plot_df):,})',
        hoverinfo='skip', showlegend=False,
    ))
    # Ring underlay: one LARGER dot per visible gene, in the gene's ring colour, drawn BEFORE
    # the fill traces so the exposed rim reads as a thick ring. gl3d hard-caps marker outline
    # width (marker.line.width), so a genuinely thick ring needs this two-marker trick.
    # Populated (V/D-aware, from the same masks) by applyRanges; empty until then.
    fig.add_trace(go.Scatter3d(
        x=[], y=[], z=[], mode='markers',
        marker=dict(size=6, color='#333', opacity=1.0, line=dict(width=0)),
        hoverinfo='skip', showlegend=False, name='ring',
    ))
    area_ring_index = len(fig.data) - 1

    NA_LABEL = '— no priority area —'
    hl = highlighted.copy()
    hl['_area'] = (hl['disease_area'].fillna(NA_LABEL)
                   if 'disease_area' in hl.columns else NA_LABEL)
    # Control targets (e.g. GAK) — genes whose only significant compound(s) are
    # controls — are drawn as grey diamonds in a dedicated "control" trace, pulled
    # out of their disease-area group. (Plotly 3D has no 'star' marker; 'diamond'
    # is the closest distinct symbol.)
    hl['_ctrl'] = hl['gene'].isin(set(control_genes))
    _areas_present = set(hl.loc[~hl['_ctrl'], '_area'])
    area_order = [a for a in disease_area_colors if a in _areas_present]
    if NA_LABEL in _areas_present:
        area_order.append(NA_LABEL)

    area_data = []          # plain coord arrays per colour trace, for the slider JS
    area_trace_indices = []  # trace indices that the sliders restyle (colour traces)

    def _add_colour_trace(grp, name, color, symbol='circle'):
        # Rendering a gene-name text label for every point is the dominant cost in a
        # gl3d scatter (thousands of 3D text sprites can take tens of seconds to lay
        # out at the initial Plotly.newPlot). When the range sliders are present, start
        # markers-only (fast paint); applyRanges() re-enables 'markers+text' for the
        # in-range subset only when it's small enough to be readable (<= labelMax).
        # The label data/styling is still emitted so the JS can switch text on with no
        # re-layout of the data. Without sliders, keep the original always-on labels.
        _init_mode = 'markers' if range_sliders else 'markers+text'
        _hov = _hover_text(grp)   # one payload, reused by the trace and the slider-JS blob
        trace_kw = dict(
            x=grp[x_col], y=grp[y_col], z=grp['_zplot'],
            mode=_init_mode,
            marker=dict(size=[gene_size.get(str(g), _sb[0]) for g in grp['gene']],
                        color=color, symbol=symbol, opacity=1.0,
                        line=dict(color='#333', width=(0 if range_sliders else 1))),  # ring drawn by the underlay when sliders present
            text=grp['gene'], textposition='top center',
            textfont=dict(size=10, color='black'),
            hovertext=_hov, hoverinfo='text',
            name=name,
            showlegend=(str(color_mode_default).upper() != 'V'),  # disease-area keys only in D mode
        )
        if have_compounds:
            # customdata = just the gene name; heavy entries live in __GENE_COMPOUNDS__.
            trace_kw['customdata'] = list(grp['gene'])
        fig.add_trace(go.Scatter3d(**trace_kw))
        area_trace_indices.append(len(fig.data) - 1)
        area_data.append({
            'x': [round(float(v), 4) for v in grp[x_col]],   # 4 dp: identical dot positions, smaller data.js
            'y': [round(float(v), 4) for v in grp[y_col]],
            'z': [round(float(v), 4) for v in grp['_zplot']],
            'gene': list(grp['gene']),
            'hover': list(_hov),
            'color': color,   # disease-area colour, restored by the D colour mode
        })

    for area in area_order:
        grp = hl[(hl['_area'] == area) & (~hl['_ctrl'])]
        if grp.empty:
            continue
        _add_colour_trace(grp, f'{area} ({len(grp)})',
                          disease_area_colors.get(area, na_area_color))

    ctrl_grp = hl[hl['_ctrl']]
    if not ctrl_grp.empty:
        _add_colour_trace(ctrl_grp, f'control ({len(ctrl_grp)})',
                          '#9e9e9e', symbol='diamond')

    # Pinned-genes overlay — initially empty; the search box drives it (JS sets
    # x/y/z/text/customdata/symbol on pin). Per-point shape: circle when the pin has a
    # visible compound (looks like a normal in-selection dot), diamond when it doesn't.
    # Deliberately NOT added to area_trace_indices, so the range sliders / filters never
    # touch it — a pinned gene stays visible regardless of every filter.
    # markers-only: labels are drawn via scene.annotations (refreshLabels), the SAME 11px
    # SVG path as every other gene — gl3d trace-text renders oversized.
    # showlegend=False: the master "★ pinned" toggle (HTML, below the legend) is the single
    # control for the overlay; a native legend key would be redundant and, since pins can be
    # circles or diamonds, its single glyph would misrepresent the shapes.
    # Pin ring underlay (same two-marker trick for the pin overlay); drawn before the pin
    # fill trace so the fill sits on top. Populated (size/colour/symbol per pin) by buildPinTrace.
    fig.add_trace(go.Scatter3d(
        x=[], y=[], z=[], mode='markers',
        marker=dict(size=6, color='#333', symbol='diamond', opacity=1.0, line=dict(width=0)),
        hoverinfo='skip', showlegend=False, name='pin ring',
    ))
    pin_ring_index = len(fig.data) - 1
    fig.add_trace(go.Scatter3d(
        x=[], y=[], z=[], mode='markers',
        marker=dict(size=6, color='#1D3557', symbol='diamond',
                    opacity=1.0, line=dict(width=0)),   # ring drawn by the pin underlay
        text=[], customdata=[], hovertext=[], hoverinfo='text', name='★ pinned',
        showlegend=False,
    ))
    pin_trace_index = len(fig.data) - 1

    # Validation-mode legend keys: 3 empty traces whose swatches carry the V-mode palette
    # (purple dependent / orange independent / light-blue other). They hold no data, so they
    # never affect the plot — the JS colour toggle just flips showlegend between these and the
    # disease-area traces, so the top-right legend follows the V/D mode. Shown in V by default.
    # A single None point (not x=[]) so gl3d actually renders a legend entry — empty traces don't.
    val_legend_trace_indices = []
    _val_default_show = str(color_mode_default).upper() == 'V'
    for _vk, _vlab in [('dependent', validated_label), ('independent', devalidated_label), ('rest', 'other')]:
        _c = validation_colors.get(_vk, {})
        fig.add_trace(go.Scatter3d(
            x=[None], y=[None], z=[None], mode='markers',
            marker=dict(size=7, color=_c.get('fill', '#cccccc'), opacity=0.95,
                        line=dict(color=_c.get('ring', '#333'), width=3.5)),
            name=_vlab, hoverinfo='skip', showlegend=_val_default_show,
        ))
        val_legend_trace_indices.append(len(fig.data) - 1)

    # Range-slider config. Trace 0 = grey backdrop, trace 1 = ring underlay; the colour
    # traces follow (area_trace_indices); the JS slices them to the in-range subset per move.
    ranges_cfg = None
    if range_sliders:
        # Sliders span the full plotted range. Default handles = a box that keeps
        # ~the corner-subset SIZE of genes "high on all three axes" (an axis-aligned
        # box can't reproduce the distance-based corner set — its bounding box is
        # far larger — so we binary-search a common lower percentile that yields
        # roughly `target` genes in the x≥·∧y≥·∧z≥· intersection).
        target = max(1, min(len(corner_df), len(plot_df)))
        xv = plot_df[x_col].to_numpy(dtype=float)
        yv = plot_df[y_col].to_numpy(dtype=float)
        zv = plot_df['_zplot'].to_numpy(dtype=float)

        def _count(p):
            return int(((xv >= np.quantile(xv, p)) & (yv >= np.quantile(yv, p))
                        & (zv >= np.quantile(zv, p))).sum())
        _plo, _phi = 0.0, 0.99
        for _ in range(40):
            _pm = (_plo + _phi) / 2
            if _count(_pm) > target:
                _plo = _pm
            else:
                _phi = _pm
        _p = _plo

        def _nice_step(span):
            # a 1/2/5·10ⁿ step giving ~100-250 divisions, so round handle values (MS 10,
            # association 0.6) land EXACTLY on the grid instead of on min+k·(span/200).
            if not (span > 0):
                return 1.0
            raw = span / 250.0
            mag = 10.0 ** np.floor(np.log10(raw))
            return float(next((m * mag for m in (1, 2, 5, 10) if raw <= m * mag), 10 * mag))

        def _axis_cfg(v, label):
            lo, hi = float(v.min()), float(v.max())
            step = _nice_step(hi - lo)
            smin = float(np.floor(lo / step) * step)   # snap grid ends to step multiples so the
            smax = float(np.ceil(hi / step) * step)    # handle can reach round numbers precisely
            _lo = float(np.clip(round(float(np.quantile(v, _p)) / step) * step, smin, smax))
            return {'min': smin, 'max': smax, 'step': step, 'lo': _lo, 'hi': smax, 'label': label}
        ranges_cfg = {
            'x': _axis_cfg(xv, x_label),
            'y': _axis_cfg(yv, y_label),
            'z': _axis_cfg(zv, z_label),
            'areaTraces': area_trace_indices,
            'zFitPad': (None if z_log else z_fit_pad),   # None -> Plotly autorange over all genes
        }
        # Per-axis default lower-handle overrides, e.g. {'y': 0.35} to start the
        # association handle at 0.35 (clamped to the axis range).
        for _ax, _lo in (range_defaults or {}).items():
            if _ax in ranges_cfg:
                ranges_cfg[_ax]['lo'] = float(np.clip(_lo, ranges_cfg[_ax]['min'],
                                                      ranges_cfg[_ax]['max']))
        # labelMax: a readable ceiling on how many gene-name labels render at once
        # (drawing them all — ~4,600+ SVG annotations — was the ~30 s cost). Floor at 800
        # so widening the ranges past the initial focus box actually surfaces more labels
        # (previously it stayed frozen at the small focus-box count); the initial focus box
        # can label more if it's bigger; hard ceiling 1000. refreshLabels() spreads this
        # budget EVENLY across the MS-score range rather than clustering at the top.
        _lx, _ly, _lz = ranges_cfg['x']['lo'], ranges_cfg['y']['lo'], ranges_cfg['z']['lo']
        _focus_n = int(((xv >= _lx) & (yv >= _ly) & (zv >= _lz)).sum())
        ranges_cfg['labelMax'] = int(min(max(_focus_n + 20, 800), 1000))
        print(f'  [range_sliders] default box ≈ {_focus_n} genes; '
              f'gene labels shown while ≤ {ranges_cfg["labelMax"]} in range '
              f'(drag handles to widen/narrow)')

    # Plot placement/sizing is handled by CSS: `.plotly-graph-div` is pinned to a fixed box to
    # the right of the filter panel and above the range panel (see the style block), and Plotly
    # (responsive) fills that box. So the scene uses the full paper domain + auto aspect here —
    # the box keeps it centred and fully visible on any viewport without domain/aspect hacks.
    fig.update_layout(
        height=height, width=width, title=title,
        scene=dict(
            xaxis=dict(title=x_label, showbackground=False,
                       gridcolor='lightgrey', zeroline=False),
            yaxis=dict(title=y_label, showbackground=False,
                       gridcolor='lightgrey', zeroline=False),
            zaxis=dict(title=z_label, type=('log' if z_log else 'linear'),
                       showbackground=False, gridcolor='lightgrey', zeroline=False),
            bgcolor='white',
        ),
        # nudge the gene legend down from the very top so the HTML size-key can dock above it
        # (fitBox re-applies the same y=0.88 on every resize/2D toggle — keep them in sync)
        legend=dict(itemsizing='constant', yanchor='top', y=0.88),
        margin=dict(l=0, r=0, b=0, t=(40 if title else 10)),
    )

    # 5) optional standalone HTML with on-hover structure thumbnails
    if html_path:
        os.makedirs(os.path.dirname(html_path), exist_ok=True)
        # 'directory' writes plotly.py's BUNDLED (offline) plotly.min.js next to the
        # HTML and references it relatively — no CDN fetch on every open (measured the
        # dominant real-world load cost) and fully offline. Keep plotly.min.js
        # alongside the HTML, like the _data.js / volcanoes_px / srb_png sidecars.
        fig.write_html(html_path, include_plotlyjs='directory')
        import json as _json
        # Emit large data via JSON.parse("...") not as JS object literals: the engine
        # scans a string literal cheaply and the native JSON parser is far faster than
        # parsing a multi-MB object literal as source (big page load-time win).
        def _jsp(obj):
            # allow_nan=False: NaN is not JSON, and JSON.parse would stop the page script (no dots, no filters)
            s = _json.dumps(obj, allow_nan=False).replace('</', '<\\/')   # neutralise premature </script>
            return 'JSON.parse(' + _json.dumps(s) + ')'

        # Resolve activity_defaults against the ACTUAL level labels (e.g. the data
        # uses 'Single (1)', 'Low (2-10)' — not bare 'Single'/'Low'). Match case-
        # insensitively by substring so ['Single','Low'] hits 'Single (1)' etc.
        # If nothing matches, fall back to all-ticked (None) rather than an empty
        # set — an empty JS array is truthy and would untick everything.
        _act_def = None
        if activity_defaults:
            _wanted = [str(a).strip().lower() for a in activity_defaults]
            _act_def = [a for a in all_activities
                        if any(w in a.lower() for w in _wanted)]
            if _act_def:
                print(f'  [activity_defaults] focus view starts on {_act_def}')
            else:
                print(f'  [activity_defaults] none of {list(activity_defaults)} '
                      f'matched present levels {list(all_activities)} — '
                      f'defaulting to all activities ticked')
                _act_def = None

        # Research-derived gene-level filters (Target filters section). Each buckets a
        # free-text field of the gene_research record into a canonical category for a
        # tickbox filter, adding a "(no data)" bucket only if some plotted (highlighted)
        # gene lacks a record. All three share the one gene_research pass below.
        _dep_order = ['Pan-essential', 'Selective', 'Non-essential', 'Other']
        _conf_order = ['High', 'Med', 'Low', 'Other']        # research confidence
        _lof_order = ['Yes', 'No', 'Maybe', 'Other']         # LoF therapeutic benefit

        def _prefix_cat(s, order):
            # canonical category = first entry in `order` whose lowercase prefix the
            # free text starts with; 'Other' if non-empty but unmatched, '' if empty.
            s = str(s or '').strip().lower()
            if not s:
                return ''
            for c in order:
                if c != 'Other' and s.startswith(c.lower()):
                    return c
            return 'Other'

        def _depmap_cat(s):
            s = str(s or '').strip().lower()
            if not s:
                return ''
            if s.startswith('pan-essential'):
                return 'Pan-essential'
            if s.startswith('non-essential'):
                return 'Non-essential'
            if s.startswith('selective'):
                return 'Selective'
            return 'Other'
        # Research is only ever shown for a PLOTTED gene (hover/click/pin), so drop any
        # record whose gene isn't a dot — a whole-genome research file (~10K genes) would
        # otherwise ship records for thousands of unreachable genes in the sidecar. This
        # keeps research available for every plotted gene while bounding the payload.
        if gene_research:
            _plotted = set(plot_df['gene'])
            _n_all = len(gene_research)
            gene_research = {g: r for g, r in gene_research.items() if g in _plotted}
            _mb = len(_json.dumps(gene_research)) / 1e6
            print(f'  [gene_research] {len(gene_research)}/{_n_all} records kept '
                  f'(plotted genes only) — {_mb:.1f} MB injected')
        gene_depmap, gene_conf, gene_lof = {}, {}, {}
        if gene_research:
            for _g, _rec in gene_research.items():
                if isinstance(_rec, dict):
                    _c = _depmap_cat(_rec.get('depmap_dependency'))
                    if _c:
                        gene_depmap[_g] = _c
                    _cc = _prefix_cat(_rec.get('confidence'), _conf_order)
                    if _cc:
                        gene_conf[_g] = _cc
                    _lc = _prefix_cat(_rec.get('lof_therapeutic_benefit'), _lof_order)
                    if _lc:
                        gene_lof[_g] = _lc

        def _cats_with_nodata(gene_map, order):
            cats = [c for c in order if c in set(gene_map.values())]
            if cats and any(g not in gene_map for g in highlighted['gene']):
                cats = cats + ['(no data)']
            return cats
        depmap_cats = _cats_with_nodata(gene_depmap, _dep_order)
        conf_cats = _cats_with_nodata(gene_conf, _conf_order)
        lof_cats = _cats_with_nodata(gene_lof, _lof_order)

        # Resolve which category boxes start ticked. None => all ticked; a list keeps
        # only the matching present categories (exact or prefix, case-insensitive);
        # an empty list => none ticked. Returned to JS as a list, or 'null' for all.
        def _resolve_defaults(defaults, cats):
            if defaults is None:
                return None
            wanted = [str(d).strip().lower() for d in defaults]
            return [c for c in cats
                    if any(c.lower() == w or c.lower().startswith(w) for w in wanted)]
        depmap_def = _resolve_defaults(depmap_defaults, depmap_cats)
        conf_def = _resolve_defaults(conf_defaults, conf_cats)
        lof_def = _resolve_defaults(lof_defaults, lof_cats)

        # Target validation (Y/N) filter: "Yes" -> validated_targets, "No" ->
        # devalidated_targets. Only emit a category if at least one plotted gene
        # carries it, so the dropdown appears only when it can do something.
        _hl_genes = set(highlighted['gene'])
        validated_set = [str(g) for g in (validated_targets or [])]
        devalidated_set = [str(g) for g in (devalidated_targets or [])]
        validation_cats = []
        if _hl_genes & set(validated_set):
            validation_cats.append(validated_label)
        if _hl_genes & set(devalidated_set):
            validation_cats.append(devalidated_label)
        validation_def = _resolve_defaults(validation_defaults, validation_cats)

        # Compound-validation (FBXO31 dependent/independent) filter: mirror of the target
        # one but keyed by compound id. Restrict the injected sets + categories to compounds
        # actually present in the panel, so the dropdown only shows when it can act.
        _present_cmps = (set(str(c) for c in compounds_df['compound'])
                         if (compounds_df is not None and len(compounds_df)
                             and 'compound' in compounds_df.columns) else set())
        cmp_validated_set = [c for c in (str(x) for x in (validated_compounds or [])) if c in _present_cmps]
        cmp_devalidated_set = [c for c in (str(x) for x in (devalidated_compounds or [])) if c in _present_cmps]
        cmp_validation_cats = []
        if cmp_validated_set:
            cmp_validation_cats.append(compound_validated_label)
        if cmp_devalidated_set:
            cmp_validation_cats.append(compound_devalidated_label)
        cmp_validation_def = _resolve_defaults(compound_validation_defaults, cmp_validation_cats)

        # The data blobs (compound panels, patents, research, area metadata, plate/
        # activity/range config) are NOT needed to first-paint the 3D plot — only
        # once a gene is hovered/clicked or a filter is touched. Emitting them inline
        # forces the browser to tokenise several MB (dominated by __GENE_COMPOUNDS__)
        # before the plot can appear. Instead write them to a DEFERRED sidecar .js:
        #   * the main document stays small (Plotly figure + handlers) → fast parse
        #     and first-paint of the dots;
        #   * the sidecar downloads in parallel and runs right before DOMContentLoaded,
        #     so every global is set by the time the handlers (which all wait on
        #     DOMContentLoaded) wire up — nothing is lost, it's the same globals.
        # A <script defer src> (not fetch) is used deliberately: the HTML is opened
        # via file:// double-click, where fetch() of a local file is CORS-blocked but
        # a same-folder external script loads fine.
        # plate -> date (string) for the nested-by-date Plates filter; only the plates
        # actually present in the panel, undated ones omitted (JS buckets them as "(no date)").
        _plate_dates_map = ({str(p): str(plate_dates[p]) for p in all_plates
                             if plate_dates.get(p) is not None}
                            if plate_dates else {})
        # plates to start ticked (None -> all). Restrict to plates actually present.
        _plate_def = (None if plate_defaults is None
                      else [str(p) for p in plate_defaults if str(p) in set(map(str, all_plates))])
        # gene -> plotted [x, y, z] (z is _zplot, the rendered z) + sorted name list,
        # for the search box / pin overlay. Built from plot_df = ALL genes, so any gene
        # is pinnable (incl. zero-R² genes greyed out of the default range).
        _gene_xyz = {str(g): [round(float(x), 4), round(float(y), 4), round(float(z), 4)] for g, x, y, z in
                     zip(plot_df['gene'], plot_df[x_col], plot_df[y_col], plot_df['_zplot'])}
        _all_genes = sorted(_gene_xyz)
        # gene -> marker colour for the pin overlay, matching the area-trace colouring:
        # control genes grey, else disease_area colour (na_area_color when missing).
        _ctrl_set = set(control_genes)
        _areas_col = (plot_df['disease_area'] if 'disease_area' in plot_df.columns
                      else pd.Series([None] * len(plot_df), index=plot_df.index))
        _gene_color = {str(g): ('#9e9e9e' if g in _ctrl_set else
                                (disease_area_colors.get(a, na_area_color) if pd.notna(a) else na_area_color))
                       for g, a in zip(plot_df['gene'], _areas_col)}
        # compound -> target genes (pinning a compound pins its target genes) + sorted
        # compound list for the search autocomplete. Built from compounds_df.
        _compound_genes = {}
        if (compounds_df is not None and len(compounds_df)
                and {'compound', 'gene'} <= set(compounds_df.columns)):
            for _c, _sub in compounds_df.groupby('compound'):
                _compound_genes[str(_c)] = sorted({str(g) for g in _sub['gene']})
        _all_compounds = sorted(_compound_genes)
        # Compound tab: [Molecule-Batch ID, gene, compound, report codes, next step, comment] per tested target
        _st = [str(c).lower() for c in compound_table_columns if str(c).lower() in REPORT_STATUS_COLUMNS]
        _ct_rows = ([] if compound_table is None else
                    [r[:3] + [''.join(s or '-' for s in r[3:-2]), r[-2], r[-1]] for r in
                     compound_table.reindex(columns=['molecule_batch_id', 'gene', 'compound', *_st, *REPORT_TEXT_COLUMNS])
                     .fillna('').astype(str).values.tolist()])
        # Compound tab Targets toggle: the hot targets that the page holds, in the page spelling
        _page_genes = {str(g).upper(): str(g) for g in set(custom if have_compounds else {}) | {r[1] for r in _ct_rows}}
        hot_set = sorted({_page_genes[k] for k in (str(g).strip().upper() for g in (hot_targets or [])) if k in _page_genes})
        if hot_targets:
            print(f'  [hot_targets] {len(hot_set)} of {len(set(hot_targets))} hot targets are in the page')
        data_js = (
            'window.__GENE_COMPOUNDS__ = ' + _jsp({g: e for g, e in custom.items() if g != '-'} if have_compounds else {}) + ';\n'
            'window.__SILENT__ = ' + _jsp(custom.get('-', []) if have_compounds and silent_df is not None else []) + ';\n'
            'window.__PAGE_SIZE__ = ' + str(int(page_size)) + ';\n'
            'window.__PLATES__ = ' + _jsp(list(all_plates)) + ';\n'
            'window.__PLATE_DATES__ = ' + _jsp(_plate_dates_map) + ';\n'
            'window.__PLATE_DEFAULTS__ = ' + (_jsp(_plate_def) if _plate_def is not None else 'null') + ';\n'
            'window.__VALIDATION_SUFFIXES__ = ' + _jsp([str(s) for s in (plate_validation_suffixes or [])]) + ';\n'
            'window.__ACTIVITIES__ = ' + _jsp(list(all_activities)) + ';\n'
            'window.__ACTIVITY_DEFAULTS__ = ' + (_jsp(_act_def) if _act_def else 'null') + ';\n'
            'window.__ACTIVITY_NO_LEVEL__ = ' + _json.dumps(bool(activity_no_level)) + ';\n'
            'window.__CONTROL_COMPOUNDS__ = ' + _jsp([str(c) for c in (control_compounds or [])]) + ';\n'
            'window.__CONTROL_DEFAULT_ON__ = ' + _json.dumps(bool(control_default_on)) + ';\n'
            'window.__CONTAMINANT_COMPOUNDS__ = ' + _jsp([str(c) for c in (contaminant_compounds or [])]) + ';\n'
            'window.__CONTAMINANT_DEFAULT_ON__ = ' + _json.dumps(bool(contaminant_default_on)) + ';\n'
            'window.__RANGES__ = ' + _jsp(ranges_cfg) + ';\n'
            'window.__AREA_DATA__ = ' + _jsp(area_data) + ';\n'
            'window.__PIN_TRACE__ = ' + str(int(pin_trace_index)) + ';\n'
            'window.__AREA_RING_TRACE__ = ' + str(int(area_ring_index)) + ';\n'   # ring-underlay trace (area dots)
            'window.__PIN_RING_TRACE__ = ' + str(int(pin_ring_index)) + ';\n'     # ring-underlay trace (pin overlay)
            'window.__RING_PX__ = ' + _json.dumps(float(ring_px)) + ';\n'          # ring rim thickness (px)
            'window.__ALL_GENES__ = ' + _jsp(_all_genes) + ';\n'
            'window.__GENE_XYZ__ = ' + _jsp(_gene_xyz) + ';\n'
            'window.__GENE_COLOR__ = ' + _jsp(_gene_color) + ';\n'
            'window.__GENE_SIZE__ = ' + _jsp(gene_size) + ';\n'          # gene -> dot px (static #significant-compounds)
            'window.__SIZE_BUCKETS__ = ' + _jsp(_sb) + ';\n'             # the 6 bucket sizes, for the size legend
            'window.__ALL_COMPOUNDS__ = ' + _jsp(_all_compounds) + ';\n'
            'window.__COMPOUND_GENES__ = ' + _jsp(_compound_genes) + ';\n'
            'window.__VOLCANO_MODE__ = '
            + _json.dumps('svg' if (volcano_significant and 'significant'
                                    in (volcano_source.columns if volcano_source is not None else []))
                          else ('path' if (volcano_dir and html_path) else 'b64')) + ';\n'
            'window.__VOLCANO_BASE__ = ' + _json.dumps(_volcano_base) + ';\n'
            'window.__STEM_TRACE__ = ' + _jsp(stem_trace) + ';\n'   # {vk: {gene: [fx,fy,aspect,isHit]}} for the hover trace (http + file://)
            'window.__VPOS__ = ' + (_jsp(vpos) if vpos else 'null') + ';\n'   # volcano gene search: {id, genes, axrect, xlim}
            'window.__UBI__ = ' + (_jsp(ubi) if ubi else 'null') + ';\n'   # Compound tab Ubiquitinomics plots: {base, axrect, up, exp, bat, genes}
            'window.__DEV_PATH__ = ' + _json.dumps(dev_path or '') + ';\n'   # the same build shows a DEV tag under this path
            'window.__COMPOUND_TABLE__ = ' + _jsp({'cols': [str(c) for c in compound_table_columns],
                                                   'rep': [_st.index(str(c).lower()) if str(c).lower() in _st else -1
                                                           for c in compound_table_columns],   # place in the codes; -1: plates
                                                   'rows': _ct_rows, 'page': int(compound_table_page_size)}) + ';\n'
            'window.__HOT_TARGETS__ = ' + _jsp(hot_set) + ';\n'
            'window.__PNG_DPI__ = ' + _json.dumps(float(png_dpi)) + ';\n'   # PNG exports: pixels per inch
            'window.__THUMB_MODE__ = ' + _json.dumps('path' if _thumb_ext else 'b64') + ';\n'
            'window.__THUMB_DIR__ = ' + _json.dumps(_thumb_rel) + ';\n'
            'window.__GENE_RESEARCH__ = ' + _jsp(gene_research or {}) + ';\n'
            'window.__GENE_DEPMAP__ = ' + _jsp(gene_depmap) + ';\n'
            'window.__DEPMAP_CATS__ = ' + _jsp(depmap_cats) + ';\n'
            'window.__DEPMAP_DEFAULTS__ = ' + (_jsp(depmap_def) if depmap_def is not None else 'null') + ';\n'
            'window.__GENE_CONF__ = ' + _jsp(gene_conf) + ';\n'
            'window.__CONF_CATS__ = ' + _jsp(conf_cats) + ';\n'
            'window.__CONF_DEFAULTS__ = ' + (_jsp(conf_def) if conf_def is not None else 'null') + ';\n'
            'window.__GENE_LOF__ = ' + _jsp(gene_lof) + ';\n'
            'window.__LOF_CATS__ = ' + _jsp(lof_cats) + ';\n'
            'window.__LOF_DEFAULTS__ = ' + (_jsp(lof_def) if lof_def is not None else 'null') + ';\n'
            'window.__VALIDATED_TARGETS__ = ' + _jsp(validated_set) + ';\n'
            'window.__DEVALIDATED_TARGETS__ = ' + _jsp(devalidated_set) + ';\n'
            'window.__VALIDATION_CATS__ = ' + _jsp(validation_cats) + ';\n'
            'window.__VALIDATION_DEFAULTS__ = ' + (_jsp(validation_def) if validation_def is not None else 'null') + ';\n'
            'window.__VAL_LABEL_YES__ = ' + _json.dumps(str(validated_label)) + ';\n'
            'window.__VAL_LABEL_NO__ = ' + _json.dumps(str(devalidated_label)) + ';\n'
            'window.__VALIDATED_COMPOUNDS__ = ' + _jsp(cmp_validated_set) + ';\n'
            'window.__DEVALIDATED_COMPOUNDS__ = ' + _jsp(cmp_devalidated_set) + ';\n'
            'window.__CMP_VALIDATION_CATS__ = ' + _jsp(cmp_validation_cats) + ';\n'
            'window.__CMP_VALIDATION_DEFAULTS__ = ' + (_jsp(cmp_validation_def) if cmp_validation_def is not None else 'null') + ';\n'
            'window.__CMP_VAL_LABEL_YES__ = ' + _json.dumps(str(compound_validated_label)) + ';\n'
            'window.__CMP_VAL_LABEL_NO__ = ' + _json.dumps(str(compound_devalidated_label)) + ';\n'
            'window.__VALIDATION_COLORS__ = ' + _jsp(validation_colors) + ';\n'
            'window.__VAL_LEGEND_TRACES__ = ' + _jsp(val_legend_trace_indices) + ';\n'
            'window.__COLOR_MODE_DEFAULT__ = ' + _json.dumps('D' if str(color_mode_default).upper() == 'D' else 'V') + ';\n'
            'window.__LABELS_DEFAULT_ON__ = ' + _json.dumps(bool(labels_default_on)) + ';\n')
        _data_name = os.path.splitext(os.path.basename(html_path))[0] + '_data.js'
        _data_path = os.path.join(os.path.dirname(html_path), _data_name)
        with open(_data_path, 'w') as fh:
            fh.write(data_js)
        inject_data = '<script defer src="' + _data_name + '"></script>'
        with open(html_path) as fh:
            html = fh.read()
        with open(html_path, 'w') as fh:
            fh.write(html.replace('<body>', '<body>' + _LOADING_INJECT, 1)
                         .replace('</body>', inject_data + _INTERFACE_INJECT + '</body>'))
        print(f'wrote {html_path}  ({os.path.getsize(html_path) / 1e6:.1f} MB main doc)'
              f'  +  {_data_name}  ({os.path.getsize(_data_path) / 1e6:.1f} MB, deferred)')

    if nb_display:
        fig.show()

    if return_panels:
        return fig, highlighted, _panels_out
    return fig, highlighted


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Per-compound volcano plot (one gene highlighted)
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

def plot_volcano(df, compound, gene,
                 *,
                 key='compound', sig_col=None,
                 fc_thresh=1.0, p_thresh=0.05,
                 xmin=-5.0, xmax=5.0,
                 figsize=(6, 6), dpi=100,
                 up_color='#008bfb', down_color='#ff0051',
                 ax=None, title=None):
    """
    Volcano plot for a single compound (or plate / experiment, see ``key``), with target gene(s) highlighted.

    For the given ``compound``, collapse multi-batch/plate replicates per gene
    using mean ``logfc`` and min ``pvalue``. Genes are coloured by significance
    bucket (up / down / ns) at the supplied thresholds, and ``gene`` is ringed
    + annotated so you can see where the target of interest lands relative to
    the rest of the proteome.

    :param df df: must contain columns ``compound``, ``genes``, ``logfc``, ``pvalue``.
    :param str compound: the ``key`` value to plot, e.g. ``'SRB-0000615'`` (or a plate, a contrast).
    :param str|list gene: gene symbol(s) to ring + label (e.g. ``'KDM1B'`` or ``['GLTP', 'STAT2']``);
        a gene not measured for that compound is skipped (with a note).
    :param str key: column that ``compound`` selects on (default ``'compound'``; e.g. ``'plate'`` or
        ``'uniquecontrast'`` for one experiment).
    :param str sig_col: if given, colour by this flag column (> 0 = significant, max per gene; e.g. the
        export/database ``'significant'``), as the interface volcano does, instead of the
        ``fc_thresh`` / ``p_thresh`` buckets (2026-10-26).
    :param float fc_thresh, p_thresh: logfc / p-value thresholds for the
        significance buckets and the dashed reference lines.
    :param float xmin, xmax: x-axis limits (logfc range).
    :param tuple figsize: figure size in inches, used only when ``ax is None``.
    :param int dpi: DPI for the new figure, used only when ``ax is None``.
    :param str up_color, down_color: hex strings for significantly up/down dots.
    :param Axes ax: existing matplotlib Axes to draw into; if ``None`` a new
        figure is created.
    :param str title: optional custom title; default = ``f'{compound}  (N genes)'``.
    :return df: the per-gene aggregate frame
        (``genes``, ``logfc``, ``pvalue``, ``nlog10p``; + ``significant`` with ``sig_col``), useful for downstream
        filtering of the volcano data without recomputing the aggregation.
    """
    import matplotlib.pyplot as plt

    sub = df[df[key] == compound][['genes', 'logfc', 'pvalue'] + ([sig_col] if sig_col else [])].dropna()
    if sub.empty:
        print(f'> {compound}: no rows')
        return None
    # collapse multi-batch/plate replicates per gene: mean logfc, min p
    aggspec = {'logfc': ('logfc', 'mean'), 'pvalue': ('pvalue', 'min')}
    if sig_col:
        aggspec['significant'] = (sig_col, 'max')
    agg = sub.groupby('genes').agg(**aggspec).reset_index()
    agg['nlog10p'] = -np.log10(agg['pvalue'].clip(lower=1e-300))

    # classify: the flag column if given, else the logfc / p-value thresholds
    if sig_col:
        up   = (agg['significant'] > 0) & (agg['logfc'] > 0)
        down = (agg['significant'] > 0) & (agg['logfc'] < 0)
    else:
        up   = (agg['logfc'] >=  fc_thresh) & (agg['pvalue'] <= p_thresh)
        down = (agg['logfc'] <= -fc_thresh) & (agg['pvalue'] <= p_thresh)
    ns   = ~(up | down)

    if ax is None:
        fig, ax = plt.subplots(figsize=figsize, dpi=dpi)
    ax.scatter(agg.loc[ns,   'logfc'], agg.loc[ns,   'nlog10p'],
               s=8,  c='lightgrey', edgecolor='none', alpha=0.6,
               label=f'ns ({ns.sum()})')
    ax.scatter(agg.loc[up,   'logfc'], agg.loc[up,   'nlog10p'],
               s=10, c=up_color,    edgecolor='none', alpha=0.85,
               label=f'up ({up.sum()})')
    ax.scatter(agg.loc[down, 'logfc'], agg.loc[down, 'nlog10p'],
               s=10, c=down_color,  edgecolor='none', alpha=0.85,
               label=f'down ({down.sum()})')

    # threshold guides
    ax.axhline(-np.log10(p_thresh), ls='--', lw=0.7, c='#888')
    ax.axvline(+fc_thresh,          ls='--', lw=0.7, c='#888')
    ax.axvline(-fc_thresh,          ls='--', lw=0.7, c='#888')

    # highlight the target gene(s)
    for g in ([gene] if isinstance(gene, str) else list(gene)):
        tg = agg[agg['genes'] == g]
        if tg.empty:
            print(f'> {g} not measured for {compound}')
            continue
        ax.scatter(tg['logfc'], tg['nlog10p'],
                   s=70, facecolor='none', edgecolor='black', lw=1.5, zorder=5)
        ax.annotate(g,
                    xy=(tg['logfc'].iat[0], tg['nlog10p'].iat[0]),
                    xytext=(8, 6), textcoords='offset points',
                    fontsize=11, fontweight='bold',
                    arrowprops=dict(arrowstyle='-', lw=0.7))

    ax.set_xlim(xmin, xmax)
    ax.set_xlabel('logfc')
    ax.set_ylabel('-log10(p-value)')
    # title=None -> default caption; title='' -> no title (the interface labels
    # the volcano in its HTML panel instead); any other string -> used verbatim.
    ax.set_title(f'{compound}  ({len(agg):,} genes)' if title is None else title)
    ax.legend(loc='best', fontsize=8, frameon=False)
    plt.tight_layout()
    return agg


# Coarse functional categories for colouring volcanoes "by function" instead of
# by up/down direction. Priority-ordered: the FIRST category whose any keyword is
# a substring of a gene's concatenated GO/Reactome term names wins (so specific
# processes beat generic ones). Keywords match term_name from gene2term.parquet.
CATEGORY_KEYWORDS = [
    ('DNA replication',           ['dna replication', 'pre-replicative', 'replication fork',
                                    'replication origin', 'origin of replication', 'dna-dependent dna']),
    ('DNA repair / HR',           ['dna repair', 'homologous recombination', 'double-strand break',
                                   'mismatch repair', 'excision repair', 'dna damage', 'brca', 'atr ']),
    ('Cell cycle / mitosis',      ['cell cycle', 'mitotic', 'mitosis', 'chromosome segregation',
                                   'spindle', 'cytokinesis', 'kinetochore', 'checkpoint']),
    ('Chromatin / transcription', ['chromatin', 'histone', 'nucleosome', 'transcription',
                                   'rna polymerase', 'methylation', 'demethyl', 'acetylation']),
    ('RNA processing / splicing', ['splic', 'mrna processing', 'rna processing', 'spliceosom',
                                   'rna export', 'mrna stability']),
    ('Translation / ribosome',    ['translation', 'ribosom', 'trna', 'rrna']),
    ('Proteostasis / UPR',        ['unfolded protein', 'proteasom', 'ubiquitin', 'protein folding',
                                   'endoplasmic reticulum stress', 'erad', 'autophag', 'chaperone']),
    ('Lipid / cholesterol',       ['lipid metabolic', 'lipid biosynthe', 'lipid catabolic',
                                   'cholesterol', 'sterol', 'fatty acid', 'lipoprotein',
                                   'ppar', 'triglyceride']),
    ('Xenobiotic / oxidation',    ['cytochrome', 'xenobiotic metabolic', 'drug metab', 'p450',
                                   'biological oxidation', 'phase i -', 'phase ii', 'glutathione']),
    ('ECM / adhesion',            ['extracellular matrix', 'collagen', 'elastic fib', 'elastin',
                                   'cell adhesion', 'cell-matrix', 'integrin', 'laminin',
                                   'basement membrane']),
    ('Cytoskeleton',              ['cytoskeleton', 'actin', 'microtubule', 'intermediate filament',
                                   'tubulin']),
    ('Transport / vesicle',       ['transmembrane transport', 'ion transport', 'vesicle',
                                   'trafficking', 'endocytosis', 'exocytosis', 'slc-mediated',
                                   'solute', 'golgi']),
    ('Signaling',                 ['signal transduction', 'signaling pathway', 'signaling by',
                                   'mapk cascade', 'kinase cascade']),
    ('Immune / inflammation',     ['immune', 'interferon', 'inflammat', 'cytokine', 'antigen',
                                   'complement', 'interleukin']),
    ('Metabolism (other)',        ['metabolic process', 'biosynthetic process', 'catabolic process',
                                   'tca cycle', 'glycolysis', 'oxidative phosphoryl', 'nucleotide']),
]

CATEGORY_COLORS = {
    'DNA replication':           '#1f77b4',
    'DNA repair / HR':           '#0b3d91',
    'Cell cycle / mitosis':      '#17becf',
    'Chromatin / transcription': '#9467bd',
    'RNA processing / splicing': '#c5b0d5',
    'Translation / ribosome':    '#8c564b',
    'Proteostasis / UPR':        '#e377c2',
    'Lipid / cholesterol':       '#bcbd22',
    'Xenobiotic / oxidation':    '#ff7f0e',
    'ECM / adhesion':            '#2ca02c',
    'Cytoskeleton':              '#98df8a',
    'Transport / vesicle':       '#7f7f7f',
    'Signaling':                 '#d62728',
    'Immune / inflammation':     '#e7969c',
    'Metabolism (other)':        '#ffbb78',
    'Other':                     '#cfcfcf',
}


def _term_category(term_name_lower, keywords):
    """Category for a single term name (first keyword match by priority), or None."""
    for cat, kws in keywords:
        if any(k in term_name_lower for k in kws):
            return cat
    return None


def categorize_genes(gene2term, genes=None, keywords=CATEGORY_KEYWORDS, default='Other'):
    """Map each gene to ONE coarse functional category from its GO/Reactome
    annotations, for colouring volcanoes / labelling proteins by function.

    Assignment is **specificity-weighted consensus**, not first-keyword-wins:
    every term is mapped to a category (via the priority-ordered ``keywords``
    table), and each category accumulates a score of ``1/sqrt(term_size)`` over
    the gene's terms (``term_size`` = #genes annotated, so specific terms count
    far more than broad GO ancestors). The gene takes the highest-scoring
    category. This way many supporting specific terms (RAD51's dozen HR/DSB-repair
    terms) beat a single tiny incidental one (an actin term), and broad ancestors
    ("DNA replication", "response to stimulus") barely contribute. Category
    priority breaks ties; genes with no categorised term map to ``default``.

    :param df gene2term: long table from build_cell_signature_annotations
        (``output/cell_signature/gene2term.parquet``) with columns ``gene``,
        ``term_id``, ``term_name``.
    :param genes: optional iterable to restrict to (and guarantee a key for);
        ``None`` categorises every gene present in ``gene2term``.
    :return dict: ``{gene: category}``.
    """
    # term specificity = number of distinct genes annotated (smaller = more specific)
    term_size = gene2term.groupby('term_id')['gene'].nunique()
    g2t = gene2term
    if genes is not None:
        genes = set(genes)
        g2t = g2t[g2t['gene'].isin(genes)]
    prio = {cat: i for i, (cat, _) in enumerate(keywords)}

    # map each unique term -> (category, size, priority); skip uncategorised terms
    terms = g2t[['term_id', 'term_name']].drop_duplicates('term_id')
    tcat = {}
    for tid, tname in terms.itertuples(index=False):
        c = _term_category(str(tname).lower(), keywords)
        if c is not None:
            tcat[tid] = (c, int(term_size.get(tid, 10 ** 9)), prio[c])

    # per gene: specificity-weighted vote (sum 1/sqrt(size)); tie -> priority
    import math
    from collections import defaultdict
    out = {}
    cats_only = g2t[g2t['term_id'].isin(tcat)]
    for gene, grp in cats_only.groupby('gene'):
        scores = defaultdict(float)
        for tid in grp['term_id'].values:
            c, sz, _ = tcat[tid]
            scores[c] += 1.0 / math.sqrt(sz)
        out[gene] = max(scores, key=lambda c: (scores[c], -prio[c]))

    pool = genes if genes is not None else set(g2t['gene'].unique())
    for g in pool:
        out.setdefault(g, default)
    return out


def gene_category_long(gene_category, collection='Function'):
    """Reshape a ``{gene: category}`` map (from :func:`categorize_genes`) into a
    ``gene2term``-shaped long frame so the coarse functional **categories** can
    be fed to :func:`ora_enrichment` / :func:`gsea_preranked` as gene sets —
    giving one enrichment score per function rather than per GO/Reactome term.

    Pass the result with ``collections=('Function',)``; remember categories are
    large sets, so relax the size caps (``max_term_size`` for ORA, ``max_size``
    for GSEA). The ``'Other'`` bucket is kept so the background ``N`` stays the
    full measured proteome — just ignore its row in the output.

    :param dict gene_category: ``{gene: category}``.
    :param str collection: value for the ``collection`` column.
    :return df: columns ``gene``, ``collection``, ``term_id``, ``term_name``
        (``term_id`` == ``term_name`` == the category).
    """
    items = list(gene_category.items())
    cats = [c for _, c in items]
    return pd.DataFrame({
        'gene':       [g for g, _ in items],
        'collection': collection,
        'term_id':    cats,
        'term_name':  cats,
    })


def _bh_fdr(pvals):
    """Benjamini-Hochberg FDR (q-values) for a 1-D array of p-values."""
    p = np.asarray(pvals, float)
    m = p.size
    order = np.argsort(p)
    q = np.empty(m)
    q[order] = (p[order] * m / np.arange(1, m + 1))
    # enforce monotonicity from the largest p downward
    q[order] = np.minimum.accumulate(q[order][::-1])[::-1]
    return np.clip(q, 0, 1)


def load_gmt(gmt_paths, *, gene_upper=True):
    """Parse MSigDB-style ``.gmt`` files into a ``gene2term`` long table for
    :func:`gsea_preranked` / :func:`ora_enrichment` — so cluster signatures can be
    qualified against curated gene sets (Hallmark, Reactome, ...) fully locally.

    Each ``.gmt`` line is ``term_name <tab> description <tab> gene1 <tab> gene2 ...``.

    :param dict gmt_paths: ``{collection: path | glob | [paths]}``; ``collection``
        (e.g. ``'Hallmark'``) becomes the ``collection`` column. Globs are expanded
        so version-stamped filenames need not be hard-coded.
    :param bool gene_upper: upper-case gene symbols (match HGNC / MSigDB symbols).
    :raises FileNotFoundError: if a collection's pattern matches no file.
    :return df: columns ``gene``, ``collection``, ``term_id``, ``term_name``
        (one row per gene-in-term; ``term_id`` == ``term_name`` == the set name).
    """
    import glob
    rows = []
    for collection, spec in gmt_paths.items():
        paths = list(spec) if isinstance(spec, (list, tuple)) else glob.glob(str(spec))
        if not paths:
            raise FileNotFoundError(f'no .gmt for collection {collection!r} matching {spec!r}')
        for path in paths:
            with open(path) as fh:
                for line in fh:
                    parts = line.rstrip('\n').split('\t')
                    if len(parts) < 3:
                        continue
                    term, _desc, *genes = parts
                    for g in genes:
                        if g:
                            rows.append((g.upper() if gene_upper else g, collection, term, term))
    return pd.DataFrame(rows, columns=['gene', 'collection', 'term_id', 'term_name'])


def mean_logfc_rank(df_raw, compounds, *, compound_col='compound', gene_col='genes',
                    logfc_col='logfc', gene_upper=True):
    """Mean per-gene logFC across a set of compounds — the 'mean proteome change'
    of a signature cluster, as a signed ranking for :func:`gsea_preranked`.

    :param df df_raw: per-(compound, gene) differential table.
    :param iterable compounds: compound ids defining the cluster.
    :param bool gene_upper: upper-case gene symbols (match the gene-set table).
    :return Series: index = gene, value = mean logFC across the cluster.
    """
    sub = df_raw[df_raw[compound_col].isin(set(compounds))]
    r = sub.groupby(gene_col)[logfc_col].mean()
    if gene_upper:
        r.index = r.index.astype(str).str.upper()
        r = r.groupby(level=0).mean()
    return r.dropna()


def _term_members(gene2term, collections, universe):
    """{(collection, term_id, term_name): frozenset(genes ∩ universe)} restricted
    to ``collections`` and the gene ``universe`` (set)."""
    g = gene2term[gene2term['collection'].isin(collections) & gene2term['gene'].isin(universe)]
    out = {}
    for key, sub in g.groupby(['collection', 'term_id', 'term_name'], sort=False):
        out[key] = frozenset(sub['gene'])
    return out


def ora_enrichment(gene_set, background, gene2term, *,
                   collections=('GO_BP', 'Reactome'),
                   min_overlap=3, max_term_size=500, fdr=None, top_n=None):
    """Over-representation analysis via the **hypergeometric test** (one-tailed
    Fisher's exact): is each GO/Reactome term over-represented in ``gene_set``
    vs ``background``?

    Operates on a *thresholded* set (e.g. the significant-down genes of a
    volcano). The background should be the **measured proteome** — using the
    whole genome inflates membrane/secreted terms. Per collection the universe
    ``N`` is the background genes carrying ≥1 annotation in that collection, and
    ``n`` the gene_set genes within it; ``K``/``k`` are the term's hits in
    background / gene_set. p = ``hypergeom.sf(k-1, N, K, n)``; BH-FDR is pooled
    across all tested terms.

    :param gene_set: iterable of query genes (one direction at a time).
    :param background: iterable of measured genes (the universe).
    :param df gene2term: long table (gene, collection, term_id, term_name).
    :param collections: which annotation collections to test.
    :param int min_overlap: drop terms with < this many query hits (k).
    :param int max_term_size: drop terms broader than this (K) — generic noise.
    :param float fdr: if given, keep only rows with q <= fdr.
    :param int top_n: if given, return only the top_n by p-value.
    :return df: columns collection, term_id, term_name, k, K, n, N, p, fdr,
        overlap_genes — sorted by p-value.
    """
    from scipy.stats import hypergeom
    bg = set(background)
    gs = set(gene_set) & bg
    rows = []
    for coll in collections:
        members = _term_members(gene2term, [coll], bg)
        annot_bg = set().union(*members.values()) if members else set()
        N = len(annot_bg)
        n = len(gs & annot_bg)
        if N == 0 or n == 0:
            continue
        for (c, tid, tname), genes in members.items():
            K = len(genes)
            if K > max_term_size:
                continue
            k = len(genes & gs)
            if k < min_overlap:
                continue
            p = float(hypergeom.sf(k - 1, N, K, n))
            rows.append((c, tid, tname, k, K, n, N, p, sorted(genes & gs)))
    if not rows:
        return pd.DataFrame(columns=['collection', 'term_id', 'term_name',
                                     'k', 'K', 'n', 'N', 'p', 'fdr', 'overlap_genes'])
    out = pd.DataFrame(rows, columns=['collection', 'term_id', 'term_name',
                                      'k', 'K', 'n', 'N', 'p', 'overlap_genes'])
    out['fdr'] = _bh_fdr(out['p'].values)
    out = out.sort_values('p').reset_index(drop=True)
    out = out[['collection', 'term_id', 'term_name', 'k', 'K', 'n', 'N', 'p', 'fdr', 'overlap_genes']]
    if fdr is not None:
        out = out[out['fdr'] <= fdr].reset_index(drop=True)
    if top_n is not None:
        out = out.head(top_n).reset_index(drop=True)
    return out


def _running_es(pos, w, N):
    """Weighted GSEA running enrichment score. ``pos`` = ascending member
    positions in the ranked list, ``w`` = |stat| weights (len N). Returns
    (ES, peak_index)."""
    k = pos.size
    inc = np.zeros(N)
    inc[pos] = w[pos]
    s = inc.sum()
    if s == 0:
        return 0.0, 0
    inc /= s
    dec = np.full(N, 1.0 / (N - k))
    dec[pos] = 0.0
    run = np.cumsum(inc - dec)
    peak = int(np.argmax(np.abs(run)))
    return float(run[peak]), peak


def _null_es_for_size(k, n_perm, w, rng):
    """Vectorised null ES for random gene sets of size ``k`` against weights
    ``w`` — the null depends only on size, so callers cache by ``k``."""
    N = w.size
    rand = rng.random((n_perm, N))
    sel = np.argpartition(rand, k - 1, axis=1)[:, :k]          # n_perm random size-k sets
    rows = np.repeat(np.arange(n_perm), k)
    cols = sel.ravel()
    inc = np.zeros((n_perm, N))
    inc[rows, cols] = w[cols]
    inc /= inc.sum(axis=1, keepdims=True)
    dec = np.full((n_perm, N), 1.0 / (N - k))
    dec[rows, cols] = 0.0
    run = np.cumsum(inc - dec, axis=1)
    idx = np.argmax(np.abs(run), axis=1)
    return run[np.arange(n_perm), idx]


def gsea_preranked(ranks, gene2term, *,
                   collections=('GO_BP', 'Reactome'),
                   min_size=10, max_size=300, n_perm=1000,
                   weight=1.0, seed=0, fdr=None, top_n=None):
    """**GSEA-preranked** (Subramanian 2005), threshold-free: rank *all* measured
    genes by a signed statistic and test whether each term is concentrated at
    the top (induced) or bottom (suppressed) of the ranking. Catches coordinated
    subtle shifts (a whole complex nudged down) that no single gene clears the
    significance cutoff for — the complement to :func:`ora_enrichment`.

    Weighted running ES (``weight``=1). Significance from a **size-matched
    permutation null** (random gene sets of equal size; the null depends only on
    size, so it is computed once per size and reused). NES = ES / mean(|same-sign
    null|); nominal p = fraction of same-sign null with |ES| ≥ |observed|;
    BH-FDR across tested terms.

    :param Series ranks: index = gene, value = signed statistic (e.g.
        ``sign(logfc) * -log10(pvalue)``) over the measured proteome.
    :param df gene2term: long table (gene, collection, term_id, term_name).
    :param int min_size, max_size: term size bounds (genes present in ranking).
    :param int n_perm: permutations for the null (1000 default).
    :param float weight: ES weighting exponent on |stat| (GSEA default 1).
    :param int seed: RNG seed (reproducible).
    :param float fdr: if given, keep only rows with q <= fdr.
    :param int top_n: if given, return only the top_n by |NES|.
    :return df: collection, term_id, term_name, size, ES, NES, p, fdr,
        direction ('up'/'down'), leading_edge — sorted by p then |NES|.
    """
    ranks = pd.Series(ranks).dropna().sort_values(ascending=False)
    genes_sorted = list(ranks.index)
    pos_of = {g: i for i, g in enumerate(genes_sorted)}
    w = np.abs(ranks.values.astype(float)) ** weight
    N = len(genes_sorted)
    universe = set(genes_sorted)
    members = _term_members(gene2term, collections, universe)

    rng = np.random.default_rng(seed)
    null_cache = {}
    rows = []
    for (coll, tid, tname), genes in members.items():
        size = len(genes)
        if size < min_size or size > max_size:
            continue
        pos = np.sort(np.fromiter((pos_of[g] for g in genes), dtype=int, count=size))
        es, peak = _running_es(pos, w, N)
        if size not in null_cache:
            null_cache[size] = _null_es_for_size(size, n_perm, w, rng)
        null = null_cache[size]
        same = null[null > 0] if es >= 0 else null[null < 0]
        if same.size == 0:
            nes, p = np.nan, 1.0
        else:
            nes = es / np.abs(same).mean()
            p = (np.sum(np.abs(same) >= abs(es)) + 1) / (same.size + 1)
        # leading edge = members driving the peak
        if es >= 0:
            le = [genes_sorted[i] for i in pos if i <= peak]
        else:
            le = [genes_sorted[i] for i in pos if i >= peak]
        rows.append((coll, tid, tname, size, es, nes, p,
                     'up' if es >= 0 else 'down', le))
    if not rows:
        return pd.DataFrame(columns=['collection', 'term_id', 'term_name', 'size',
                                     'ES', 'NES', 'p', 'fdr', 'direction', 'leading_edge'])
    out = pd.DataFrame(rows, columns=['collection', 'term_id', 'term_name', 'size',
                                      'ES', 'NES', 'p', 'direction', 'leading_edge'])
    out['fdr'] = _bh_fdr(out['p'].values)
    out = out.sort_values(['p', 'NES'], key=lambda s: s if s.name != 'NES' else -s.abs())
    out = out.reset_index(drop=True)
    out = out[['collection', 'term_id', 'term_name', 'size', 'ES', 'NES', 'p',
               'fdr', 'direction', 'leading_edge']]
    if fdr is not None:
        out = out[out['fdr'] <= fdr].reset_index(drop=True)
    if top_n is not None:
        out = out.head(top_n).reset_index(drop=True)
    return out


def _function_enrich_one(cmpd, sub, g2cat, categories, *,
                         gene_col, logfc_col, p_col, sig_col,
                         n_perm, seed, min_overlap, run_ora, run_gsea):
    """Per-compound function-level enrichment (module-level so joblib pickles it
    cleanly). Collapses plate replicates per gene, then scores each functional
    category with ORA (on the significant down/up sets) and GSEA-preranked
    (signed -log10 p). Returns one row per category for this compound, or None."""
    sub = sub.dropna(subset=[gene_col, logfc_col, p_col])
    if sub.empty:
        return None
    a = (sub.groupby(gene_col)
            .agg(logfc=(logfc_col, 'mean'), pvalue=(p_col, 'min'), sig=(sig_col, 'max'))
            .reset_index())
    bg = set(a[gene_col])
    down = set(a.loc[(a['sig'] > 0) & (a['logfc'] < 0), gene_col])
    up = set(a.loc[(a['sig'] > 0) & (a['logfc'] > 0), gene_col])
    rec = {c: {'compound': cmpd, 'function': c, 'n_down': 0, 'n_up': 0,
               'ora_down_fdr': np.nan, 'ora_up_fdr': np.nan, 'gsea_NES': np.nan,
               'gsea_fdr': np.nan, 'gsea_direction': None, 'n_measured': len(bg)}
           for c in categories}

    g2c = dict(zip(g2cat['gene'], g2cat['term_name']))
    for g in down:
        c = g2c.get(g)
        if c in rec:
            rec[c]['n_down'] += 1
    for g in up:
        c = g2c.get(g)
        if c in rec:
            rec[c]['n_up'] += 1

    if run_ora:
        if down:
            od = ora_enrichment(down, bg, g2cat, collections=('Function',),
                                min_overlap=min_overlap, max_term_size=10 ** 9)
            for _, r in od.iterrows():
                if r['term_name'] in rec:
                    rec[r['term_name']]['ora_down_fdr'] = r['fdr']
        if up:
            ou = ora_enrichment(up, bg, g2cat, collections=('Function',),
                                min_overlap=min_overlap, max_term_size=10 ** 9)
            for _, r in ou.iterrows():
                if r['term_name'] in rec:
                    rec[r['term_name']]['ora_up_fdr'] = r['fdr']
    if run_gsea:
        ranks = pd.Series((np.sign(a['logfc']) * -np.log10(a['pvalue'].clip(lower=1e-300))).values,
                          index=a[gene_col])
        gs = gsea_preranked(ranks, g2cat, collections=('Function',),
                            min_size=5, max_size=10 ** 9, n_perm=n_perm, seed=seed)
        for _, r in gs.iterrows():
            if r['term_name'] in rec:
                rec[r['term_name']]['gsea_NES'] = r['NES']
                rec[r['term_name']]['gsea_fdr'] = r['fdr']
                rec[r['term_name']]['gsea_direction'] = r['direction']
    return pd.DataFrame(list(rec.values()))


def function_enrichment_all(df_raw, gene_category, *,
                            compound_col='compound', gene_col='genes',
                            logfc_col='logfc', p_col='pvalue', sig_col='significant',
                            n_perm=1000, n_jobs=8, run_ora=True, run_gsea=True,
                            min_overlap=3, seed=0, drop_other=True, verbose=True):
    """Per-compound enrichment of the coarse **functional categories**, for every
    compound in ``df_raw`` — parallelised across compounds with joblib.

    For each compound: collapse plate replicates per gene (mean logfc / min
    pvalue / significant-if-any), then score every function with ORA
    (hypergeometric on the significant down/up sets, measured proteome as
    background) and GSEA-preranked (signed -log10 p, threshold-free). Both FDRs
    are BH-corrected across the ~15 functions within each compound.

    :param df df_raw: per-(compound, gene[, plate]) table with ``compound_col``,
        ``gene_col``, ``logfc_col``, ``p_col``, ``sig_col``.
    :param dict gene_category: ``{gene: function}`` from :func:`categorize_genes`.
    :param int n_perm: GSEA permutations per compound (1000 default; 500 ~2x faster).
    :param int n_jobs: parallel workers (joblib loky).
    :param bool run_ora, run_gsea: toggle either test.
    :param bool drop_other: drop the ``'Other'`` category rows from the output.
    :return df: tidy ``compound × function`` table — columns ``compound``,
        ``function``, ``n_down``, ``n_up``, ``ora_down_fdr``, ``ora_up_fdr``,
        ``gsea_NES``, ``gsea_fdr``, ``gsea_direction``, ``n_measured``.
    """
    from joblib import Parallel, delayed
    import contextlib
    import joblib

    g2cat = gene_category_long(gene_category)
    categories = sorted(g2cat['term_name'].unique())
    groups = [(c, g[[gene_col, logfc_col, p_col, sig_col]])
              for c, g in df_raw[[compound_col, gene_col, logfc_col, p_col, sig_col]]
              .groupby(compound_col)]

    @contextlib.contextmanager
    def _tqdm_joblib(pbar):
        class _Cb(joblib.parallel.BatchCompletionCallBack):
            def __call__(self, *a, **k):
                pbar.update(n=self.batch_size)
                return super().__call__(*a, **k)
        old = joblib.parallel.BatchCompletionCallBack
        joblib.parallel.BatchCompletionCallBack = _Cb
        try:
            yield pbar
        finally:
            joblib.parallel.BatchCompletionCallBack = old
            pbar.close()

    def _run():
        return Parallel(n_jobs=n_jobs)(
            delayed(_function_enrich_one)(
                c, sub, g2cat, categories,
                gene_col=gene_col, logfc_col=logfc_col, p_col=p_col, sig_col=sig_col,
                n_perm=n_perm, seed=seed, min_overlap=min_overlap,
                run_ora=run_ora, run_gsea=run_gsea)
            for c, sub in groups)

    if verbose:
        with _tqdm_joblib(tqdm(total=len(groups), desc='function enrichment', unit='cmp')):
            results = _run()
    else:
        results = _run()

    out = pd.concat([r for r in results if r is not None], ignore_index=True)
    if drop_other:
        out = out[out['function'] != 'Other'].reset_index(drop=True)
    return out


def plot_function_enrichment(df, *, nes_col='gsea_NES', fdr_col='gsea_fdr',
                             label_col='function', sig=0.05,
                             show_counts=False, down_count_col='n_down',
                             up_count_col='n_up',
                             down_color='#1f77b4', up_color='#d62728',
                             ns_color='#cfcfcf', ax=None, title=None,
                             width=7, height=None):
    """Diverging **lollipop** of per-function enrichment for ONE compound — a
    readable replacement for the flat enrichment table.

    Each function is a stem from 0 to its GSEA NES, sorted so the most
    suppressed sit at the bottom and the most induced at the top. Colour encodes
    direction (suppressed = ``down_color``, induced = ``up_color``); bars are
    full-colour + dotted ``*`` when significant (``fdr_col < sig``) and faded
    grey otherwise, so the eye goes straight to the real signal.

    :param df df: one compound's rows from :func:`function_enrichment_all`
        (or the ``func_enrich`` table) — needs ``label_col``, ``nes_col``,
        ``fdr_col``.
    :param float sig: FDR threshold for the "significant" styling.
    :param bool show_counts: annotate each bar with ``n_down↓ n_up↑`` (the
        significant-gene counts) just above the stem; bars with both zero are
        left unlabelled to reduce clutter. Needs ``down_count_col`` /
        ``up_count_col`` on ``df``.
    :param Axes ax: draw into an existing Axes; new figure if ``None``.
    :return Axes: the axis drawn into.
    """
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    has_counts = show_counts and {down_count_col, up_count_col}.issubset(df.columns)
    keep = [label_col, nes_col, fdr_col] + ([down_count_col, up_count_col] if has_counts else [])
    d = df[keep].dropna(subset=[nes_col]).copy()
    d = d.sort_values(nes_col).reset_index(drop=True)
    if ax is None:
        _, ax = plt.subplots(figsize=(width, height or max(3.0, 0.4 * len(d))), dpi=110)

    for yi, r in d.iterrows():
        nes, fdr = r[nes_col], r[fdr_col]
        signif = pd.notna(fdr) and fdr < sig
        base = up_color if nes >= 0 else down_color
        col = base if signif else ns_color
        ax.plot([0, nes], [yi, yi], color=col, lw=2, alpha=0.9 if signif else 0.55, zorder=1)
        ax.scatter([nes], [yi], s=95 if signif else 40, color=col,
                   edgecolor='black' if signif else 'none', lw=0.8, zorder=2)
        if signif:
            ax.text(nes + (0.05 if nes >= 0 else -0.05), yi, '*', fontsize=14,
                    fontweight='bold', va='center', ha='left' if nes >= 0 else 'right')
        if has_counts:
            nd = 0 if pd.isna(r[down_count_col]) else int(r[down_count_col])
            nu = 0 if pd.isna(r[up_count_col]) else int(r[up_count_col])
            if nd or nu:
                ax.text(nes / 2, yi + 0.30, f'{nd}↓ {nu}↑', ha='center',
                        va='bottom', fontsize=6.5, color='#333')

    ax.axvline(0, color='#444', lw=0.8)
    ax.set_yticks(range(len(d)))
    ax.set_yticklabels(d[label_col])
    ax.set_xlabel('GSEA NES   (← suppressed     induced →)')
    m = max(abs(d[nes_col].min()), abs(d[nes_col].max())) * 1.18
    ax.set_xlim(-m, m)
    ax.grid(axis='x', ls=':', alpha=0.5)
    ax.set_axisbelow(True)
    ax.set_title(title or 'Per-function enrichment')
    ax.legend(handles=[
        Line2D([0], [0], marker='o', color='w', markerfacecolor=down_color,
               markeredgecolor='black', markersize=8, label=f'suppressed (FDR<{sig:g})'),
        Line2D([0], [0], marker='o', color='w', markerfacecolor=up_color,
               markeredgecolor='black', markersize=8, label=f'induced (FDR<{sig:g})'),
        Line2D([0], [0], marker='o', color='w', markerfacecolor=ns_color,
               markersize=7, label='n.s.'),
    ], loc='lower right', fontsize=8, frameon=False)
    plt.tight_layout()
    return ax


def select_strong_signature_compounds(
        func_enrich_all, MS, *,
        activity_bins=('Low (2-10)', 'Medium (11-25)', 'High (>25)'),
        max_abs_nes=2.0, nes_col='gsea_NES', compound_col='compound',
        activity_col='activity', verbose=True):
    """
    Restrict the per-(compound, function) enrichment table to compounds with a
    **strong, well-defined cell signature** — the cohort for the
    structure↔cell-state analysis (signature clustering + chemistry→class ML).
    Weak/diffuse compounds otherwise contribute near-noise NES vectors that blur
    the very association being tested.

    A compound qualifies only if BOTH hold:

      1. **Response-magnitude floor** — its MS ``activity_col`` is in
         ``activity_bins`` (``ndown ≥ 2`` by default), dropping Silent / Single.
      2. **Dominant signature axis** — its peak ``|NES|`` across functions is
         ``≥ max_abs_nes``, i.e. the signature has a clear leading direction.

    Deliberately **not** gated on ``gsea_fdr``: GSEA-preranked flags a
    "significant" function for ~all compounds (including Silent), so the FDR
    can't separate signal from noise here; magnitude + peak NES can.

    :param df func_enrich_all: tidy output of :func:`function_enrichment_all`.
    :param df MS: unified MS metadata (``compound`` | ``activity`` | …).
    :param activity_bins: MS activity labels to keep.
    :param float max_abs_nes: minimum peak ``|NES|`` for a compound to qualify.
    :param str nes_col: GSEA NES column in ``func_enrich_all``.
    :param str compound_col: compound id column (in both frames).
    :param str activity_col: activity column in ``MS``.
    :param bool verbose: print aggregate before/after counts (no compound IDs).
    :return: row subset of ``func_enrich_all`` for the qualifying compounds.
    """
    active = set(MS.loc[MS[activity_col].isin(list(activity_bins)), compound_col])
    peak = func_enrich_all.groupby(compound_col)[nes_col].apply(
        lambda s: np.nanmax(np.abs(s.to_numpy())) if s.notna().any() else np.nan)
    strong = set(peak.index[peak >= max_abs_nes])
    keep = active & strong
    out = func_enrich_all[func_enrich_all[compound_col].isin(keep)]
    if verbose:
        n_in, n_out = func_enrich_all[compound_col].nunique(), out[compound_col].nunique()
        print(f'> strong-signature cohort: activity in {list(activity_bins)} '
              f'AND max|NES| >= {max_abs_nes}')
        print(f'  {n_in:,} -> {n_out:,} compounds '
              f'(magnitude floor: {len(active):,} | peak-NES: {len(strong):,})')
    return out


def label_signature_clusters(means, prefix='C'):
    """
    Name each signature cluster by its single most-extreme function (largest
    ``|mean NES|``) with a direction arrow — e.g. ``C0: Cell cycle ↓``.

    Replaces the older ``down {idxmin} | up {idxmax}`` two-sided label. On a
    dominant single up/down axis (small K) the clusters are mirror images, so the
    secondary pole (e.g. 'Transport / vesicle') appears as ``up`` in one cluster
    and ``down`` in the other and reads as noise; the strongest pole is the
    defining phenotype. K-agnostic: one label per row of ``means``.

    :param df means: cluster × function mean-NES table (index = cluster id), as
        produced by ``NES.groupby(labels).mean()``.
    :param str prefix: cluster-id prefix (``C`` -> ``C0``, ``C1`` …).
    :return: dict ``{cluster_id: label}`` keyed by the index of ``means``.
    """
    def _dom(row):
        f = row.abs().idxmax()                                 # strongest |NES| function
        return f"{f.split(' / ')[0]} {'↓' if row[f] < 0 else '↑'}"
    return {c: f'{prefix}{c}: {_dom(means.loc[c])}' for c in means.index}


def signature_matrix_from_enrichment(func_enrich_all, *, value_col='gsea_NES',
                                     compound_col='compound', func_col='function',
                                     fill=0.0):
    """Pivot :func:`function_enrichment_all` output into a compound × function
    **fingerprint matrix** — each compound a row, each functional category a
    column, value = ``value_col`` (GSEA NES by default). This is the per-compound
    "cell signature" used for similarity. Missing function/compound cells (e.g. a
    function dropped for a small measured set) are filled with ``fill`` (0 =
    neutral NES).

    :param df func_enrich_all: tidy output of :func:`function_enrichment_all`.
    :return df: index = compound, columns = function, values = NES.
    """
    M = func_enrich_all.pivot_table(index=compound_col, columns=func_col, values=value_col)
    return M.fillna(fill)


def compound_distance_matrix(features, *, metric='cosine', compound_col=None,
                             exclude_self=True):
    """Pairwise compound × compound **distance** matrix (smaller = more similar),
    in the same DataFrame layout as ``Rdkit_tools.get_*_distance_matrix`` so it
    feeds straight into ``Rdkit_tools.get_NN_from_dist_matrix(d, top=N)``.

    Works on any per-compound feature matrix — the functional fingerprint from
    :func:`signature_matrix_from_enrichment` (cosine on the 15-D NES vector =
    "same cell signature"), or a gene-level logfc table (use ``metric='correlation'``
    for a CMap-style connectivity distance).

    ``cosine`` distance (``1 - cosine_similarity``) is the default: it compares
    the *pattern* of up/down functions and is invariant to overall signature
    magnitude, so a strong and a mild proliferation-arrest compound still score
    as near neighbours.

    :param features: either a DataFrame indexed by compound (feature columns
        only), or one with a ``compound_col`` column + feature columns.
    :param str metric: any ``sklearn.metrics.pairwise_distances`` metric
        (``'cosine'``, ``'euclidean'``, ``'correlation'``, ...).
    :param str compound_col: name of the compound-id column if ``features`` isn't
        already indexed by compound; ``None`` -> use the index.
    :param bool exclude_self: set the diagonal to NaN so a compound's own row is
        dropped from nearest-neighbour queries (NaN sorts last in
        ``get_NN_from_dist_matrix``).
    :return df: square distance matrix, index = columns = compound ids.
    """
    from sklearn.metrics import pairwise_distances
    if compound_col is not None and compound_col in getattr(features, 'columns', []):
        idx = list(features[compound_col])
        X = features.drop(columns=[compound_col]).to_numpy(dtype=float)
    else:
        idx = list(features.index)
        X = features.to_numpy(dtype=float)
    D = pairwise_distances(X, metric=metric)
    if exclude_self:
        np.fill_diagonal(D, np.nan)          # fill on the writable ndarray
    return pd.DataFrame(D, index=idx, columns=idx)


def per_class_report(y_true, y_pred, proba, classes, names=None, sep_width=82):
    """One-vs-rest per-class metrics (Accuracy / F1 / ROC_auc / PR_auc / MCC) plus
    a MACRO average, printed in the project's standard format::

        > <label>:	 Accuracy: .., F1: .., ROC_auc: .., PR_auc: .., MCC: ..
        ----
        >> MACRO:	 Accuracy: .., F1: .., ROC_auc: .., PR_auc: .., MCC: ..

    Each class is scored as a binary one-vs-rest problem. ``proba`` columns must
    align to ``classes`` order (e.g. from ``cross_val_predict(method='predict_proba')``
    or ``clf.predict_proba``). ``names`` optionally maps class -> display label.

    :param y_true, y_pred: arrays of class labels.
    :param proba: (n_samples, n_classes) probability matrix aligned to ``classes``.
    :param classes: ordered class labels matching ``proba`` columns.
    :param dict names: optional {class: display label}.
    :return df: per-class + MACRO metrics table (also printed).
    """
    from sklearn.metrics import (accuracy_score, f1_score, roc_auc_score,
                                 average_precision_score, matthews_corrcoef)
    y_true = np.asarray(y_true)
    y_pred = np.asarray(y_pred)
    sep = '-' * sep_width
    rows = []
    for i, c in enumerate(classes):
        yt = (y_true == c).astype(int)
        yp = (y_pred == c).astype(int)
        pc = proba[:, i]
        a = accuracy_score(yt, yp)
        f = f1_score(yt, yp, zero_division=0)
        r = roc_auc_score(yt, pc) if 0 < yt.sum() < len(yt) else float('nan')
        p = average_precision_score(yt, pc) if yt.sum() > 0 else float('nan')
        m = matthews_corrcoef(yt, yp) if yt.sum() > 0 else float('nan')
        lab = (names or {}).get(c, c)
        print(f'> {lab}:\t Accuracy: {a:.2f}, F1: {f:.2f}, ROC_auc: {r:.2f}, PR_auc: {p:.2f}, MCC: {m:.2f}')
        print(sep)
        rows.append({'class': lab, 'Accuracy': a, 'F1': f, 'ROC_auc': r, 'PR_auc': p, 'MCC': m})
    out = pd.DataFrame(rows)
    macro = out[['Accuracy', 'F1', 'ROC_auc', 'PR_auc', 'MCC']].mean()
    print(sep)
    print(f">> MACRO:\t Accuracy: {macro['Accuracy']:.2f}, F1: {macro['F1']:.2f}, "
          f"ROC_auc: {macro['ROC_auc']:.2f}, PR_auc: {macro['PR_auc']:.2f}, MCC: {macro['MCC']:.2f}")
    return out


# Fixed axes rectangle (figure fraction: left, bottom, right, top) for the base
# volcano — replaces bbox_inches='tight' so a data point's image fraction is a
# deterministic linear function of its (logfc, nlog10p), letting the focal-gene
# ring be injected as a cheap SVG overlay instead of re-rendering per gene.
_VOLCANO_AXRECT = (0.185, 0.15, 0.965, 0.945)


def _stem_shared_ymax(compounds_df, vsrc, suffixes):
    """Shared volcano y-max per validation stem so a stem's volcanoes are visually comparable.

    A stem = a compound's validation conditions (plates ending in a ``suffixes`` entry —
    WT/MLN/KO/BIND) plus the primary-screen volcano attached to it. Every volcano in the stem is
    rescaled to the stem's tallest y (max ``-log10 p``). Returns ``{vk: ymax}`` ONLY for the volcanoes
    that get scaled UP — the tallest keeps its auto scale (no override → its on-disk cache stays
    valid, so it is not re-rendered). ``vsrc`` carries the vk in a ``'compound'`` column (the render
    slices it by that name). No-op ({}) when there is no compounds_df / suffixes / stem member.
    """
    import re
    _sufs = [str(s).upper() for s in (suffixes or ())]
    if compounds_df is None or 'uniquecontrast' not in compounds_df.columns or not _sufs:
        return {}
    _valre = re.compile(r'(' + '|'.join(_sufs) + r')$', re.I)
    cdf = compounds_df[['compound', 'plate', 'uniquecontrast']].copy()
    cdf['plate'] = cdf['plate'].astype(str)
    cdf['uniquecontrast'] = cdf['uniquecontrast'].astype(str)
    cdf['_isval'] = cdf['plate'].map(lambda p: bool(_valre.search(p)))
    cdf['_prim'] = compounds_df['is_primary'].to_numpy() if 'is_primary' in compounds_df.columns else False
    _stem_vks = set(cdf.loc[cdf['_isval'] | cdf['_prim'], 'uniquecontrast'])
    if not _stem_vks:
        return {}
    # per-contrast own y-max (matches _volcano_base_svg), scoped to stem members only (cheap groupby)
    _pmin = (vsrc.loc[vsrc['compound'].astype(str).isin(_stem_vks), ['compound', 'pvalue']]
             .dropna().assign(compound=lambda d: d['compound'].astype(str))
             .groupby('compound')['pvalue'].min())
    _own = {str(k): max(-np.log10(max(float(v), 1e-300)) * 1.05, 1.0) for k, v in _pmin.items()}
    # stem groups: (compound, plate-stem) -> validation vks; each compound's primaries join its stems
    _groups, _prim_by_cmp = {}, {}
    for _c, _p, _vk, _isv, _isp in zip(cdf['compound'], cdf['plate'], cdf['uniquecontrast'],
                                       cdf['_isval'], cdf['_prim']):
        if _isv:
            _groups.setdefault((_c, _valre.sub('', _p)), set()).add(_vk)
        if _isp:
            _prim_by_cmp.setdefault(_c, set()).add(_vk)
    out = {}
    for (_c, _stem), _vks in _groups.items():
        _vks = _vks | _prim_by_cmp.get(_c, set())
        _ym = max((_own.get(v, 1.0) for v in _vks), default=1.0)
        for v in _vks:
            if _ym > _own.get(v, 1.0) + 1e-9:      # only volcanoes scaled UP need an override
                out[v] = max(out.get(v, 0.0), _ym)
    return out


def _volcano_data_hash(vsrc, vks, sig_col='significant'):
    """Hash of each experiment's volcano rows (``genes``, ``logfc``, ``pvalue`` and the colour column
    ``sig_col``), as ``{vk: 16 hex digits}``. ``vsrc`` carries the vk in a ``'compound'`` column (the render
    slices it by that name). The row order does not change the hash (a sum of row hashes, modulo 2**64)."""
    cols = [c for c in ('genes', 'logfc', 'pvalue', sig_col) if c in vsrc.columns]
    sub = vsrc.loc[vsrc['compound'].isin(list(vks)), ['compound'] + cols]
    h = pd.util.hash_pandas_object(sub[cols], index=False)
    return {str(k): f'{int(v):016x}' for k, v in h.groupby(sub['compound'], observed=True).sum().items()}


def _volcano_base_svg(df, uniquecontrast,
                      *,
                      key='uniquecontrast', sig_col='significant',
                      fc_thresh=1.0, p_thresh=0.05,
                      xmin=-8.0, xmax=8.0, size_px=350,
                      up_color='#008bfb', down_color='#ff0051', ns_color='lightgrey',
                      focal_genes=None, ymax_override=None):
    """
    Render ONE experiment's interactive volcano *without* a focal-gene ring — the
    expensive, focal-gene-independent part (rasterised grey cloud + vector
    significant points with ``<title>`` tooltips + threshold lines + axes). This is
    rendered once per ``uniquecontrast`` and shared across every focal gene via
    :func:`_apply_ring`, which is far cheaper than the old per-(gene, experiment) render.

    Uses a FIXED axes rectangle (``_VOLCANO_AXRECT``) instead of ``bbox_inches='tight'``
    so the image is exactly ``size_px`` square and the axis→image mapping is known.

    :param set focal_genes: if given, ``geom['xy']`` keeps ONLY these genes' positions
        (the genes that will actually be ringed for this experiment) — a large memory
        saving vs storing every measured gene (~500× fewer when few genes are focal).
        ``None`` keeps all genes (single-shot callers).
    :return: ``(svg_str, geom)`` where ``geom`` holds the mapping constants
        (``W``/``H`` in pt, axis rect, x/y limits) and ``xy`` = ``{gene: (logfc, nlog10p)}``
        for placing the ring. ``('', None)`` on empty/failure.
    """
    import io
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    has_sig = sig_col in df.columns
    cols = ['genes', 'logfc', 'pvalue'] + ([sig_col] if has_sig else [])
    sub = df[df[key] == uniquecontrast][cols].dropna(subset=['genes', 'logfc', 'pvalue'])
    if sub.empty:
        return '', None
    aggspec = {'logfc': ('logfc', 'mean'), 'pvalue': ('pvalue', 'min')}
    if has_sig:
        aggspec['significant'] = (sig_col, 'max')
    agg = sub.groupby('genes').agg(**aggspec).reset_index()
    agg['nlog10p'] = -np.log10(agg['pvalue'].clip(lower=1e-300))
    if 'significant' in agg.columns:
        sig = agg['significant'].astype(float) > 0
    else:
        sig = (agg['logfc'].abs() >= fc_thresh) & (agg['pvalue'] <= p_thresh)
    up = sig & (agg['logfc'] > 0)
    down = sig & (agg['logfc'] < 0)
    ns = ~sig
    # y-max: auto per volcano, unless a shared per-validation-stem override is passed (so a stem's
    # WT/MLN/KO/BIND + primary volcanoes share one scale). Never below the data's own max.
    _auto_ymax = float(max(agg['nlog10p'].max() * 1.05, 1.0))
    ymin, ymax = 0.0, (max(float(ymax_override), _auto_ymax) if ymax_override is not None else _auto_ymax)

    L, B, R, T = _VOLCANO_AXRECT
    fig = plt.figure(figsize=(size_px / 100, size_px / 100), dpi=100)
    ax = fig.add_axes([L, B, R - L, T - B])
    gid2gene = {}
    try:
        # rasterised grey background (one image inside the SVG, not thousands of nodes)
        ax.scatter(agg.loc[ns, 'logfc'], agg.loc[ns, 'nlog10p'], s=6, c=ns_color,
                   edgecolor='none', alpha=0.5, rasterized=True, zorder=1)
        # one vector collection per direction (vectorised, not a scatter-per-point loop);
        # gids are assigned to the collection's children afterward for <title> tooltips.
        for mask, color, pfx in [(down, down_color, 'down'), (up, up_color, 'up')]:
            m = agg.loc[mask]
            if m.empty:
                continue
            sc = ax.scatter(m['logfc'], m['nlog10p'], s=14, c=color,
                            edgecolor='none', zorder=3)
            sc.set_gid('sig-' + pfx)
            for j, gname in enumerate(m['genes']):
                gid2gene[f'{pfx}{j}'] = str(gname)
        ax.axhline(-np.log10(p_thresh), ls='--', lw=0.7, c='#888')
        ax.axvline(+fc_thresh, ls='--', lw=0.7, c='#888')
        ax.axvline(-fc_thresh, ls='--', lw=0.7, c='#888')
        ax.set_xlim(xmin, xmax)
        ax.set_ylim(ymin, ymax)
        ax.set_xlabel('logfc')
        ax.set_ylabel('-log10(p-value)')
        ax.set_title('')   # the panel labels the volcano in HTML
        buf = io.StringIO()
        fig.savefig(buf, format='svg')
    except Exception:
        plt.close(fig)
        return '', None
    plt.close(fig)

    # inject <title>gene</title> into each significant point. matplotlib emits one <g
    # id="sig-down/up"> whose <use> children are the points in order; tag each child.
    try:
        ET.register_namespace('', 'http://www.w3.org/2000/svg')
        root = ET.fromstring(buf.getvalue())
        ns_uri = '{http://www.w3.org/2000/svg}'
        _W = _H = None
        _vb = root.get('viewBox')
        if _vb:
            try:
                _p = [float(x) for x in _vb.replace(',', ' ').split()]
                _W, _H = _p[2], _p[3]
            except Exception:
                _W = _H = None
        for el in root.iter():
            gid = el.get('id')
            if gid in ('sig-down', 'sig-up'):
                pfx = 'down' if gid == 'sig-down' else 'up'
                # matplotlib emits <defs> then one <g> per point, in order; tag each <g>.
                pts = [c for c in el if c.tag.split('}')[-1] == 'g']
                for j, c in enumerate(pts):
                    gname = gid2gene.get(f'{pfx}{j}')
                    if gname is None:
                        continue
                    t = ET.Element(ns_uri + 'title')   # first child = native SVG tooltip
                    t.text = gname
                    c.insert(0, t)
        svg_str = ET.tostring(root, encoding='unicode')
    except Exception:
        svg_str = buf.getvalue()
        _W = _H = size_px * 0.72

    geom = {'L': L, 'B': B, 'R': R, 'T': T,
            'xmin': float(xmin), 'xmax': float(xmax), 'ymin': ymin, 'ymax': ymax,
            'W': float(_W or size_px * 0.72), 'H': float(_H or size_px * 0.72),
            'xy': {str(g): (float(x), float(y))
                   for g, x, y in zip(agg['genes'], agg['logfc'], agg['nlog10p'])
                   if focal_genes is None or str(g) in focal_genes}}
    return svg_str, geom


def _xml_escape(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


def _ring_frac(geom, gene):
    """Focal gene's ring centre as (fx, fy) fractions of the square base image (0..1, y
    down), from ``geom``'s fixed axes rect. ``None`` if the gene isn't in this experiment."""
    if not geom:
        return None
    xy = geom['xy'].get(str(gene))
    if xy is None:
        return None
    x, y = xy
    fx = geom['L'] + (x - geom['xmin']) / (geom['xmax'] - geom['xmin']) * (geom['R'] - geom['L'])
    fyb = geom['B'] + (y - geom['ymin']) / (geom['ymax'] - geom['ymin']) * (geom['T'] - geom['B'])
    return (min(max(fx, 0.0), 1.0), min(max(1.0 - fyb, 0.0), 1.0))


def _apply_ring(base_svg, geom, gene, *, return_pos=False):
    """
    Overlay the focal-gene ring + label onto a base volcano SVG (from
    :func:`_volcano_base_svg`) as a cheap string injection — no matplotlib re-render.
    The gene's image position is computed analytically from ``geom``'s fixed axes rect.

    Returns the SVG string, or ``(svg, fx, fy, aspect)`` when ``return_pos`` — where
    (fx, fy) is the ring centre as a fraction of the image (0..1, y down) and
    ``aspect`` = W/H, feeding the cross-plate trace line (`ring_pos.json`).
    """
    def _ret(svg, fx=None, fy=None, aspect=None):
        return (svg, fx, fy, aspect) if return_pos else svg

    if not base_svg or not geom:
        return _ret(base_svg or '')
    _fr = _ring_frac(geom, gene)
    if _fr is None:
        return _ret(base_svg)   # focal gene absent from this experiment — no ring
    fx, fy = _fr
    W, H = geom['W'], geom['H']
    cx, cy = fx * W, fy * H
    left = fx > 0.7   # keep the label inside the image
    tx = cx - 9 if left else cx + 9
    anchor = 'end' if left else 'start'
    label = _xml_escape(gene)
    overlay = (
        '<g id="tgt-ring">'
        f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="6" fill="none" stroke="#000000" stroke-width="1.5"/>'
        f'<line x1="{cx:.2f}" y1="{cy:.2f}" x2="{tx:.2f}" y2="{cy - 6:.2f}" stroke="#000000" stroke-width="0.7"/>'
        f'<text x="{tx:.2f}" y="{cy - 8:.2f}" text-anchor="{anchor}" '
        f'font-family="sans-serif" font-size="11" font-weight="bold" fill="#000000">{label}</text>'
        '</g>')
    idx = base_svg.rfind('</svg>')
    svg = base_svg[:idx] + overlay + base_svg[idx:] if idx != -1 else base_svg
    return _ret(svg, round(fx, 4), round(fy, 4), round(W / H, 4))


def _volcano_svg_string(df, uniquecontrast, gene,
                        *,
                        key='uniquecontrast', sig_col='significant',
                        fc_thresh=1.0, p_thresh=0.05,
                        xmin=-8.0, xmax=8.0, size_px=350,
                        up_color='#008bfb', down_color='#ff0051', ns_color='lightgrey',
                        return_pos=False):
    """
    Render one experiment's interactive significant-only volcano with the focal
    ``gene`` ringed + labelled. Thin composition of :func:`_volcano_base_svg` (the
    shared, focal-gene-independent render) and :func:`_apply_ring` (the per-gene
    overlay). Kept for callers that render a single (gene, experiment) at a time;
    the interface's bulk pass renders the base once per experiment and reuses it.

    Returns the SVG string, or ``(svg, fx, fy, aspect)`` when ``return_pos``.
    """
    base, geom = _volcano_base_svg(
        df, uniquecontrast, key=key, sig_col=sig_col, fc_thresh=fc_thresh,
        p_thresh=p_thresh, xmin=xmin, xmax=xmax, size_px=size_px,
        up_color=up_color, down_color=down_color, ns_color=ns_color)
    if not base:
        return (('', None, None, None) if return_pos else '')
    return _apply_ring(base, geom, gene, return_pos=return_pos)


def _volcano_render_worker(args):
    """Module-level worker used by `plot_3d_interface` when `n_jobs > 1`.

    At module level so loky/cloudpickle can serialise it by reference. Receives a
    small pre-sliced per-key DataFrame instead of the full source. Returns a
    base64 PNG, or — when ``significant`` is set — an interactive SVG string.
    """
    import io, base64
    import matplotlib
    matplotlib.use('Agg')  # headless backend in workers
    import matplotlib.pyplot as plt
    gene, compound, sub, size_px, xmin, xmax = args[:6]
    significant = args[6] if len(args) > 6 else False
    return_pos = args[7] if len(args) > 7 else False   # also return the target ring's (fx, fy, aspect)
    if significant:
        return _volcano_svg_string(sub, compound, gene, key='compound',
                                   sig_col='significant',
                                   xmin=xmin, xmax=xmax, size_px=size_px, return_pos=return_pos)
    fig, ax = plt.subplots(figsize=(size_px / 100, size_px / 100), dpi=100)
    try:
        plot_volcano(sub, compound, gene,
                     xmin=xmin, xmax=xmax, ax=ax, title='')
        buf = io.BytesIO()
        fig.savefig(buf, format='PNG', bbox_inches='tight')
        b64 = base64.b64encode(buf.getvalue()).decode()
        return (b64, None, None, None) if return_pos else b64
    except Exception:
        return ('', None, None, None) if return_pos else ''
    finally:
        plt.close(fig)


def _volcano_base_worker(args):
    """Module-level worker: render ONE experiment's base volcano (no focal ring).

    Returns ``(vk, svg_str, geom)`` for the driver to fan out across every focal
    gene via :func:`_apply_ring`. At module level so loky can serialise it by ref.
    """
    import matplotlib
    matplotlib.use('Agg')  # headless backend in workers
    vk, sub, size_px, xmin, xmax = args[:5]
    focal = args[5] if len(args) > 5 else None   # keep only these genes' positions in geom['xy']
    ymax_override = args[6] if len(args) > 6 else None   # shared per-validation-stem y-max (else auto)
    try:
        svg, geom = _volcano_base_svg(sub, vk, key='compound', sig_col='significant',
                                      xmin=xmin, xmax=xmax, size_px=size_px, focal_genes=focal,
                                      ymax_override=ymax_override)
        return (vk, svg, geom)
    except Exception:
        return (vk, '', None)


def _volcano_cache_fname(gene, key, xlim, size_px, ext='.svg', version=''):
    """Canonical on-disk volcano cache filename for a (focal gene, volcano key) pair.

    Single source of truth for the name used by `plot_3d_interface`'s disk cache, so
    a separate re-render pass (e.g. `recompute_volcanoes`) writes files the interface
    later finds as cache hits. The key string is data-independent on purpose — the
    cache is keyed by identity + render params, NOT by the underlying p-values, so a
    data change (like flooring p-values) requires explicitly regenerating the file.

    ``version`` optionally salts the key so a change to the rendered SVG *output* can
    force regeneration for a SUBSET of volcanoes without invalidating the rest. Empty
    (default) reproduces the original key exactly, so untouched volcanoes stay cached.
    """
    import hashlib
    _pre = f'{version}|' if version else ''
    s = f'{_pre}{gene}|{key}|{xlim[0]}|{xlim[1]}|{size_px}|{ext}'
    return hashlib.md5(s.encode()).hexdigest()[:16] + ext


def _volcano_base_cache_fname(vk, xlim, size_px, ext='.svg', version='b1', ymax=None, data=None):
    """On-disk filename for ONE experiment's shared base volcano — keyed by the experiment
    (``vk``) only, NOT the focal gene. One base per experiment (vs one file per
    (gene, experiment)) collapses the ~19× duplication of the embedded raster; the focal-gene
    ring is drawn client-side from injected positions. Salt ``b1`` marks this base layout.

    ``ymax`` salts the key with a shared per-validation-stem y-max override, so ONLY the volcanoes
    that get rescaled get a new filename (and re-render); ``None`` reproduces the original key, so
    every auto-scaled volcano stays a cache hit.

    ``data`` salts the key with the experiment's data hash (:func:`_volcano_data_hash`), so a data
    change (a re-analysis, the exact p-value parse of 2026-10-21) gives a new filename and a new
    render; the same data stays a cache hit. Without it, a cached image kept old data (2026-10-23)."""
    import hashlib
    _y = f'|y{float(ymax):.4f}' if ymax is not None else ''
    _d = f'|d{data}' if data is not None else ''
    s = f'{version}|{vk}|{xlim[0]}|{xlim[1]}|{size_px}{_y}{_d}|{ext}'
    return hashlib.md5(s.encode()).hexdigest()[:16] + ext


def _volcano_image_vk(vks, vsrc, *, sig_col='significant', xlim=(-8.0, 8.0), size_px=350, stem_ymax=None):
    """``{base image filename: vk}`` with the names of the render pass (data hash + stem y-max), for a build
    that loads its panels from the cache: a plain plate-row does not carry its vk (pl[7] is empty there)."""
    vks = sorted({str(v) for v in vks})
    vhash = _volcano_data_hash(vsrc, vks, sig_col=sig_col)
    return {_volcano_base_cache_fname(vk, xlim, size_px, '.svg', ymax=(stem_ymax or {}).get(vk),
                                      data=vhash.get(vk)): vk for vk in vks}


def _volcano_gene_positions(vsrc, image_vk, genes=(), *, sig_col='significant', xlim=(-8.0, 8.0), stem_ymax=None):
    """
    Where EVERY measured gene sits in each volcano image, for the volcano gene search (2026-11-04). The rows
    and the scale are those of :func:`_volcano_base_svg`: a row with no gene, logfc, p-value or colour value
    is dropped, a gene gets its mean logfc and its min p, and the y-max of an image is
    max(1, 1.05 x its top -log10 p), or its stem override (``stem_ymax``) when that is higher.

    :param DataFrame vsrc: the volcano source, with the experiment (vk) in a ``'compound'`` column
    :param dict image_vk: ``{base image filename: vk}`` of the images to do
    :param list genes: the gene index so far; the genes it lacks are added at its end (sorted), so a file
        written earlier stays valid (a gene past its length is not measured in that image)
    :return tuple: ``(genes, images, ymax, q)``: the gene index, the sorted image names, the y-max of each
        image, and a uint8 array ``[image, gene, 2]`` of the point's axes fractions (logfc over ``xlim``,
        -log10 p over [0, y-max], each clipped to [0, 1]) x 254; 255 = not measured in that image.
    """
    images = sorted(image_vk)
    vks = [str(image_vk[f]) for f in images]
    sub = vsrc.loc[vsrc['compound'].isin(set(vks)), ['compound', 'genes', 'logfc', 'pvalue', sig_col]].dropna()
    names = sub['genes'].astype(str)
    genes = list(genes) + sorted(set(names.unique()) - set(genes))
    ng = len(genes)
    key = (pd.Categorical(sub['compound'].astype(str), categories=vks).codes.astype(np.int64) * ng
           + pd.Categorical(names, categories=genes).codes)
    agg = (pd.DataFrame({'k': key, 'logfc': sub['logfc'].to_numpy(float), 'p': sub['pvalue'].to_numpy(float)})
           .groupby('k').agg(logfc=('logfc', 'mean'), p=('p', 'min')))
    ii, gi = np.divmod(agg.index.to_numpy(), ng)
    nlp = -np.log10(np.clip(agg['p'].to_numpy(), 1e-300, None))
    own = pd.Series(nlp * 1.05).groupby(ii).max().reindex(range(len(images))).fillna(1.0).clip(lower=1.0)
    ymax = np.maximum(own.to_numpy(), [float((stem_ymax or {}).get(v, 0.0)) for v in vks])
    q = np.full((len(images), ng, 2), 255, np.uint8)
    q[ii, gi, 0] = np.rint(np.clip((agg['logfc'].to_numpy() - xlim[0]) / (xlim[1] - xlim[0]), 0, 1) * 254)
    q[ii, gi, 1] = np.rint(np.clip(nlp / ymax[ii], 0, 1) * 254)
    return genes, images, ymax, q


def _write_volcano_gene_files(volcano_dir, vsrc, image_vk, *, sig_col='significant', xlim=(-8.0, 8.0),
                              stem_ymax=None):
    """
    Write the files of the volcano gene search (2026-11-04) and return the page metadata (``__VPOS__``).
    ``<volcano_dir>/gpos/<image hash>.<index id>.js`` holds the position of every gene of the index in that
    image, as ``__vposAdd(image name, y-max, base64 of its [gene, 2] uint8 row)``; the page loads it only
    when a gene is pinned in the volcano search. Only images that have no file yet are computed, so a build
    after a data change writes files for the new images only. ``gpos/genes.json`` (build-only) keeps the
    gene index ``{id, genes}``; genes are only added at its end, and a new index gets a new id (new names).
    :return dict: ``{id, genes, axrect, xlim}`` for window.__VPOS__
    """
    import base64, json as _json, uuid
    out = os.path.join(volcano_dir, 'gpos')
    os.makedirs(out, exist_ok=True)
    idx_path = os.path.join(out, 'genes.json')
    idx = {'id': uuid.uuid4().hex[:8], 'genes': []}
    if os.path.exists(idx_path):
        with open(idx_path) as fh:
            idx = _json.load(fh)
    fname = lambda f: f'{os.path.splitext(f)[0]}.{idx["id"]}.js'
    have = set(os.listdir(out))
    todo = {f: vk for f, vk in image_vk.items() if fname(f) not in have}
    if todo:
        idx['genes'], images, ymax, q = _volcano_gene_positions(vsrc, todo, idx['genes'], sig_col=sig_col,
                                                                xlim=xlim, stem_ymax=stem_ymax)
        with open(idx_path + '.tmp', 'w') as fh:   # the index first: a file never points past a saved index
            _json.dump(idx, fh)
        os.replace(idx_path + '.tmp', idx_path)
        for f, y, row in zip(images, ymax, q):
            with open(os.path.join(out, fname(f)), 'w', encoding='utf-8') as fh:
                fh.write(f'window.__vposAdd && __vposAdd({_json.dumps(f)}, {float(y):.4f}, '
                         f'"{base64.b64encode(row.tobytes()).decode()}");\n')
    print(f'> volcano gene search: {len(idx["genes"]):,} genes x {len(image_vk):,} volcanoes '
          f'({len(todo):,} file(s) written, {len(image_vk) - len(todo):,} cached) -> {out}')
    return {'id': idx['id'], 'genes': idx['genes'], 'axrect': list(_VOLCANO_AXRECT), 'xlim': [float(x) for x in xlim]}


def _ubi_site_label(genes_ptm, gene):
    """The name of a ubiquitinomics site under one of its genes: the ';'-parts of `genes_ptm` that name this gene, once
    each (isoforms: 'PCM1_K123;PCM1_K456'), else the whole `genes_ptm`, else the gene (no site name)."""
    parts = [p for p in dict.fromkeys(str(genes_ptm).split(';')) if p.startswith(f'{gene}_')]
    return ';'.join(parts) or str(genes_ptm) or str(gene)


def _ubi_plot_svg(sites, size_px=350, up_color='#0000ff', ns_color='#dddddd'):
    """
    One plot of the Ubiquitinomics section of the Compound tab, as the user's plot (2026-12-01): logfc against
    log10(se_coeff). Each site is a grey point of one raster layer; a significant up site (significant and logfc >= 0)
    is a blue vector point with a <title> of its name (genes_ptm), so a hover shows the name. The axes rect is
    _VOLCANO_AXRECT; the limits are the data range + 5% on each side (the matplotlib default of the user's plot). The
    page draws the sites of the row's gene and of the pinned genes over the image.
    :param DataFrame sites: one experiment: genes_ptm, logfc, se_coeff, significant (bool)
    :return tuple: (svg text, [xmin, xmax, ymin, ymax])
    """
    import io
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    s = sites.assign(y=np.log10(sites['se_coeff'].where(sites['se_coeff'] > 0))).dropna(subset=['logfc', 'y'])
    lim = []
    for v in (s['logfc'], s['y']):
        lo, hi = float(v.min()), float(v.max())
        pad = (hi - lo) * 0.05 or 0.5
        lim += [lo - pad, hi + pad]
    up = s['significant'].astype(bool) & (s['logfc'] >= 0)
    L, B, R, T = _VOLCANO_AXRECT
    fig = plt.figure(figsize=(size_px / 100, size_px / 100), dpi=100)
    ax = fig.add_axes([L, B, R - L, T - B])
    ax.scatter(s.loc[~up, 'logfc'], s.loc[~up, 'y'], s=6, c=ns_color, edgecolor='none', rasterized=True, zorder=1)
    ax.scatter(s.loc[up, 'logfc'], s.loc[up, 'y'], s=14, c=up_color, edgecolor='none', zorder=3).set_gid('ubi-up')
    ax.set(xlim=lim[:2], ylim=lim[2:], xlabel='log2(foldchange)', ylabel='log10(Standard Error)')
    ax.grid(True, color='#ebebeb')
    ax.set_axisbelow(True)
    buf = io.StringIO()
    fig.savefig(buf, format='svg')
    plt.close(fig)

    # a <title> with the site name in each blue point (matplotlib writes one <g> per point, in order)
    ns = '{http://www.w3.org/2000/svg}'
    ET.register_namespace('', ns[1:-1])
    root = ET.fromstring(buf.getvalue())
    for g in root.iter(ns + 'g'):
        if g.get('id') == 'ubi-up':
            for pt, name in zip([c for c in g if c.tag == ns + 'g'], s.loc[up, 'genes_ptm'].fillna('').astype(str)):
                t = ET.Element(ns + 'title')
                t.text = name
                pt.insert(0, t)
    return ET.tostring(root, encoding='unicode'), [round(x, 6) for x in lim]


def _ubi_site_positions(sites):
    """{gene: [[site name, logfc, log10 se_coeff], ...]} of one experiment, for the page overlay (the row's gene and
    the pinned genes): a site goes under each gene of its `genes` (';', once each), named by _ubi_site_label; the
    values are rounded to 3 decimals. A site without a gene, logfc or se_coeff > 0 has no entry."""
    s = sites.assign(y=np.log10(sites['se_coeff'].where(sites['se_coeff'] > 0))).dropna(subset=['genes', 'logfc', 'y'])
    out = {}
    for genes, ptm, x, y in zip(s['genes'].astype(str), s['genes_ptm'].fillna('').astype(str), s['logfc'], s['y']):
        for g in dict.fromkeys(p.strip() for p in genes.split(';')):
            if g:
                out.setdefault(g, []).append([_ubi_site_label(ptm, g), round(float(x), 3), round(float(y), 3)])
    return out


def write_ubi_plots(experiments, sites, ubi_dir, page_dir, size_px=350, up_color='#0000ff'):
    """
    The files and the page data (window.__UBI__) of the Ubiquitinomics section of the Compound tab (2026-12-02). For
    each experiment with sites: `<ubi_dir>/<name>.svg` (_ubi_plot_svg) and `<ubi_dir>/upos/<name>.js`, which calls
    __uposAdd(image name, [xmin, xmax, ymin, ymax], {gene: [[site, logfc, log10 se], ...]}) when an open row loads it.
    The name is 12 hex characters of the md5 of the experiment's sites and the render version: a data change renders
    again, the same data is a cache hit. Not 16: prune_volcanoes.py reads a 16-hex '.svg' name in the page as a
    volcano of volcanoes_px.
    :param DataFrame experiments: Px_interface.ubi_experiments rows (uniqueubicontrast, molecule_batch_id, title), in
        page order
    :param DataFrame sites: uniqueubicontrast, genes, genes_ptm, logfc, se_coeff, significant (bool)
    :param str ubi_dir: the folder of the files (interfaces/ubiquitinomics_px)
    :param str page_dir: the folder of the HTML; the page reads the files relative to it
    :param int size_px: the image size
    :param str up_color: the colour of the significant up sites (also the page legend)
    :return dict: {base, axrect, up, exp: [[image name, title], ...] (the rows of `experiments` with sites),
        bat: {batch: [exp index, ...]}, genes: the sorted genes of these experiments}
    """
    import hashlib, json as _json
    os.makedirs(os.path.join(ubi_dir, 'upos'), exist_ok=True)
    cols = ['genes', 'genes_ptm', 'logfc', 'se_coeff', 'significant']
    by_exp = {k: v for k, v in sites.groupby('uniqueubicontrast')}
    names, n_new = {}, 0
    for uc in experiments['uniqueubicontrast'].unique():
        if uc not in by_exp:
            continue
        s = by_exp[uc][cols].sort_values(cols).reset_index(drop=True)
        h = hashlib.md5(f'u1|{size_px}|{up_color}|{s.to_csv(index=False)}'.encode()).hexdigest()[:12]
        names[uc] = f'{h}.svg'
        if os.path.exists(os.path.join(ubi_dir, names[uc])):
            continue
        svg, lim = _ubi_plot_svg(s, size_px, up_color=up_color)
        pos = _json.dumps(_ubi_site_positions(s), allow_nan=False, separators=(',', ':'))
        with open(os.path.join(ubi_dir, 'upos', f'{h}.js'), 'w', encoding='utf-8') as fh:   # the site file first: an image never lacks its sites
            fh.write(f'window.__uposAdd && __uposAdd({_json.dumps(names[uc])}, {_json.dumps(lim)}, JSON.parse({_json.dumps(pos)}));\n')
        with open(os.path.join(ubi_dir, names[uc]), 'w', encoding='utf-8') as fh:
            fh.write(svg)
        n_new += 1
    e = experiments[experiments['uniqueubicontrast'].isin(set(names))].reset_index(drop=True)
    bat = {}
    for i, b in enumerate(e['molecule_batch_id'].astype(str)):
        bat.setdefault(b, []).append(i)
    genes = sorted({g.strip() for x in sites.loc[sites['uniqueubicontrast'].isin(set(names)), 'genes'].dropna().astype(str)
                    for g in x.split(';') if g.strip()})
    print(f'> ubiquitinomics plots: {len(e):,} plots of {len(names):,} experiments, {len(bat):,} batches '
          f'({n_new:,} rendered, {len(names) - n_new:,} cached) -> {ubi_dir}')
    return {'base': os.path.relpath(ubi_dir, page_dir).replace(os.sep, '/'), 'axrect': list(_VOLCANO_AXRECT), 'up': up_color,
            'exp': [[names[u], str(t)] for u, t in zip(e['uniqueubicontrast'], e['title'])], 'bat': bat, 'genes': genes}


def recompute_volcanoes(volcano_source, pairs, volcano_dir, *,
                        volcano_key='uniquecontrast', significant=True,
                        xlim=(-8.0, 8.0), size_px=350, n_jobs=1,
                        plate_validation_suffixes=()):
    """
    Re-render a specific set of ``(focal_gene, key)`` volcanoes to ``volcano_dir``,
    overwriting the disk cache used by :func:`plot_3d_interface`. Filenames match
    :func:`_volcano_cache_fname`, so a subsequent interface build picks them up as
    cache hits (no full re-render).

    Use this to refresh volcanoes after changing the underlying data (the cache is
    NOT data-keyed, so a plain interface re-run would otherwise reuse stale images).

    :param DataFrame volcano_source: long table with ``volcano_key``, ``genes``,
        ``logfc``, ``pvalue`` (and ``significant`` when ``significant=True``).
    :param iterable pairs: iterable of ``(gene, key_value)`` to render. ``gene`` is
        the focal/ringed target; ``key_value`` selects the experiment's points.
    :param str volcano_dir: output directory (created if missing).
    :param xlim/size_px: MUST match the values passed to ``plot_3d_interface`` or the
        filenames won't line up with what the interface expects.
    :param plate_validation_suffixes: plate-name suffixes (e.g. ``('WT','MLN','KO')``) that
        the interface salts with ``version='g2v'`` (vs ``'g2'`` elsewhere). MUST match
        ``plot_3d_interface`` — else a validation-plate refresh writes a filename the interface
        never looks up (silent no-op). Requires a ``'plate'`` column on ``volcano_source``.
    :return dict: ``{'requested', 'written', 'skipped', 'dir'}``.
    """
    import os
    import base64
    pairs = [(str(g), k) for g, k in pairs]
    if not pairs:
        return {'requested': 0, 'written': 0, 'skipped': 0, 'dir': volcano_dir}
    os.makedirs(volcano_dir, exist_ok=True)
    sig = bool(significant) and ('significant' in volcano_source.columns)
    ext = '.svg' if sig else '.png'

    # Cache salt matches the interface: 'g2v' for validation (WT/MLN/KO) plates, 'g2'
    # otherwise (via a key->plate map) so a refresh overwrites the file the interface reads.
    _vre = None
    _key2plate = {}
    if plate_validation_suffixes and 'plate' in volcano_source.columns:
        import re as _re
        _vre = _re.compile('(' + '|'.join(str(s).upper() for s in plate_validation_suffixes) + ')$', _re.I)
        _key2plate = (volcano_source.drop_duplicates(volcano_key)
                      .set_index(volcano_key)['plate'].astype(str).to_dict())
    def _ver_for(k):
        _p = _key2plate.get(k)
        return 'g2v' if (_vre is not None and _p and _vre.search(_p)) else 'g2'

    # Pre-slice the source per key once; rename the key column to 'compound' so the
    # module-level worker (which filters on 'compound') can be reused as-is. Drop any
    # pre-existing 'compound' first so the rename can't create a duplicate column
    # (the source often carries both 'uniquecontrast' and a separate 'compound').
    keys = sorted({k for _, k in pairs})
    cols = ['genes', 'logfc', 'pvalue'] + (['significant'] if sig else [])
    src = (volcano_source.drop(columns=['compound'], errors='ignore')
           .rename(columns={volcano_key: 'compound'})
           if volcano_key != 'compound' else volcano_source)
    filt = (src.loc[src['compound'].isin(keys), ['compound'] + cols]
            .dropna(subset=['genes', 'logfc', 'pvalue']))
    sub_cache = {c: g for c, g in filt.groupby('compound', sort=False)}
    empty = filt.iloc[0:0]

    def _args(g, k):
        return (g, k, sub_cache.get(k, empty), size_px, xlim[0], xlim[1], sig)

    if n_jobs == 1:
        contents = [_volcano_render_worker(_args(g, k))
                    for g, k in tqdm(pairs, desc='recompute volcanoes', unit='vol', mininterval=0.5)]
    else:
        import contextlib
        import joblib as _joblib
        from joblib import Parallel, delayed
        # bridge joblib's per-batch completion callback to a tqdm bar
        @contextlib.contextmanager
        def _tqdm_joblib(pbar):
            class _Cb(_joblib.parallel.BatchCompletionCallBack):
                def __call__(self, *a, **kw):
                    pbar.update(n=self.batch_size)
                    return super().__call__(*a, **kw)
            prev = _joblib.parallel.BatchCompletionCallBack
            _joblib.parallel.BatchCompletionCallBack = _Cb
            try:
                yield pbar
            finally:
                _joblib.parallel.BatchCompletionCallBack = prev
                pbar.close()
        with _tqdm_joblib(tqdm(total=len(pairs), desc='recompute volcanoes', unit='vol', mininterval=0.5)):
            contents = Parallel(n_jobs=n_jobs, backend='loky')(
                delayed(_volcano_render_worker)(_args(g, k)) for g, k in pairs)

    written = skipped = 0
    for (g, k), content in zip(pairs, contents):
        if not content:
            skipped += 1
            continue
        path = os.path.join(volcano_dir, _volcano_cache_fname(g, k, xlim, size_px, ext, version=_ver_for(k)))
        if sig:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(content)
        else:
            with open(path, 'wb') as fh:
                fh.write(base64.b64decode(content))
        written += 1
    print(f'> recompute_volcanoes: {written:,} written, {skipped:,} empty/failed '
          f'(of {len(pairs):,} requested) -> {volcano_dir}')
    return {'requested': len(pairs), 'written': written, 'skipped': skipped,
            'dir': volcano_dir}


def floor_zero_pvalues_and_refresh_volcanoes(measure, volcano_dir, *,
                                             drop_plates=(), volcano_key='uniquecontrast',
                                             xlim=(-8.0, 8.0), size_px=350, n_jobs=1,
                                             floor_inplace=True, plate_validation_suffixes=()):
    """
    Floor 0.0 p-values to the smallest non-zero p-value and refresh ONLY the cached
    volcanoes of experiments that had >=1 floored target.

    A p-value of 0.0 -> +inf under -log10 and is clipped at 1e-300 by the renderers
    (plots at y=300). Flooring zeros to ``pmin`` (smallest observed non-zero p) caps the
    y-axis at ``-log10(pmin)`` instead. The volcano disk cache is keyed by identity +
    render params (NOT data), so the affected images are overwritten explicitly via
    :func:`recompute_volcanoes`; :func:`plot_3d_interface` then picks them up as cache
    hits. This is a one-off cache-refresh utility: new experiments are rendered fresh
    (and already floored) by the interface, so only run it when an EXISTING cached
    experiment's p-values changed.

    Crash-safe: renders from a floored COPY first; ``measure`` is floored in place (when
    ``floor_inplace``) only AFTER the re-render succeeds, so a failed render leaves the
    zeros intact and the call stays re-runnable.

    :param DataFrame measure: per-(gene x experiment) table with ``pvalue``,
        ``significant``, ``logfc``, ``plate``, ``genes`` and ``volcano_key`` columns.
    :param str volcano_dir: cache directory whose images are overwritten — MUST match the
        ``plot_3d_interface`` ``volcano_dir``/``xlim``/``size_px`` or filenames won't align.
    :param drop_plates: noisy plates excluded before rendering (as in the interface build).
    :param bool floor_inplace: floor ``measure`` in place after a successful re-render.
    :return dict: ``{'n_floored', 'n_experiments', 'pmin', 'n_pairs', 'stats'}``;
        ``stats`` is ``None`` (and ``pmin`` is ``None``) when there were no zeros to floor.
    """
    was_zero = measure['pvalue'].eq(0.0)
    if not was_zero.any():
        return {'n_floored': 0, 'n_experiments': 0, 'pmin': None, 'n_pairs': 0, 'stats': None}
    pmin = measure.loc[measure['pvalue'] > 0, 'pvalue'].min()
    assert pd.notna(pmin), 'no non-zero p-values to floor to'
    affected = set(measure.loc[was_zero, volcano_key].unique())

    # render from a FLOORED COPY (don't touch `measure` yet); same plate-drop + significant-
    # down-hit rule the interface uses, restricted to the experiments that had a floored target.
    meas = measure[~measure['plate'].isin(list(drop_plates))].copy()
    meas.loc[meas['pvalue'].eq(0.0), 'pvalue'] = pmin
    pairs = (meas[(meas['significant'] == 1) & (meas['logfc'] < 0)
                  & meas[volcano_key].isin(affected)]
             [['genes', volcano_key]].dropna().drop_duplicates())
    stats = recompute_volcanoes(
        meas, pairs.itertuples(index=False, name=None), volcano_dir,
        volcano_key=volcano_key, significant=True, xlim=xlim, size_px=size_px, n_jobs=n_jobs,
        plate_validation_suffixes=plate_validation_suffixes)

    if floor_inplace:   # re-render succeeded -> match `measure` to the regenerated images
        measure.loc[was_zero, 'pvalue'] = pmin
    return {'n_floored': int(was_zero.sum()), 'n_experiments': len(affected),
            'pmin': float(pmin), 'n_pairs': len(pairs), 'stats': stats}


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Global plate-quality scan + drop validation
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

def assess_plates_globally(
    df_raw, MF_features, genes,
    *,
    label_col='logfc_corrected',
    plate_col='MSPlate',
    rf_params=None,
    min_train=20,
    min_test=5,
    n_rf_jobs=8,
    seed=0,
    drop_frac_neg=0.5,
    drop_median_r2=0.0,
    verbose=True,
):
    """
    Per-gene leave-one-plate-out CV across many genes, aggregated to a single
    drop recommendation that should help the majority of genes.

    For every (gene, plate) pair, train RF on every compound's mean label across
    plates ≠ P and predict its plate-P measurement. The resulting (gene × plate)
    R² matrix is then aggregated per plate.

    A plate is recommended for drop when BOTH:
      * fraction of genes with LOPO R² < 0 exceeds ``drop_frac_neg`` (default 0.5)
      * median R² across genes is below ``drop_median_r2`` (default 0.0)

    :return dict: {'lopo_matrix', 'plate_scores', 'recommended_drop'}.
    """
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.metrics import r2_score

    if rf_params is None:
        rf_params = {'n_estimators': 100, 'max_depth': 20,
                     'max_features': 'sqrt', 'min_samples_leaf': 1}

    df = df_raw.dropna(subset=[plate_col]).copy()
    if label_col not in df.columns:
        raise ValueError(f'label_col {label_col!r} not in df_raw')

    feat_cols = [c for c in MF_features.columns if c != 'compound']
    rows = []
    for gene in tqdm(genes, desc='LOPO matrix', disable=not verbose):
        sub = df[df['genes'] == gene]
        if sub.empty:
            continue
        # collapse intra-plate replicates
        cp = sub.groupby(['compound', plate_col])[label_col].mean().reset_index()
        plates_here = cp[plate_col].unique()
        for P in plates_here:
            tr = (cp[cp[plate_col] != P]
                  .groupby('compound')[label_col].mean()
                  .reset_index().rename(columns={label_col: 'label'}))
            te = (cp[cp[plate_col] == P][['compound', label_col]]
                  .rename(columns={label_col: 'label'}))
            tr_xy = pd.merge(MF_features, tr, on='compound').dropna()
            te_xy = pd.merge(MF_features, te, on='compound').dropna()
            if len(tr_xy) < min_train or len(te_xy) < min_test:
                continue
            try:
                rf = RandomForestRegressor(**rf_params, n_jobs=n_rf_jobs,
                                            random_state=seed)
                rf.fit(tr_xy[feat_cols], tr_xy['label'])
                yhat = rf.predict(te_xy[feat_cols])
                yte  = te_xy['label'].values
                r2 = r2_score(yte, yhat) if len(yte) >= 2 else float('nan')
            except Exception:
                r2 = float('nan')
            rows.append({'gene': gene, 'plate': P, 'r2': r2,
                         'n_train': len(tr_xy), 'n_test': len(te_xy)})

    lopo_long = pd.DataFrame(rows)
    if lopo_long.empty:
        if verbose:
            print('> no (gene, plate) pairs survived the train/test minima')
        return {'lopo_matrix': pd.DataFrame(),
                'plate_scores': pd.DataFrame(),
                'recommended_drop': []}

    lopo_matrix = lopo_long.pivot(index='gene', columns='plate', values='r2')
    n_eval = lopo_matrix.notna().sum(axis=0)
    plate_scores = pd.DataFrame({
        'n_genes_evaluated':      n_eval,
        'frac_genes_negative_r2': (lopo_matrix < 0).sum(axis=0) / n_eval.replace(0, np.nan),
        'median_r2':              lopo_matrix.median(axis=0),
        'mean_r2_clipped':        lopo_matrix.clip(lower=-1, upper=1).mean(axis=0),
    }).sort_values('median_r2', ascending=True)

    drop_mask = ((plate_scores['frac_genes_negative_r2'] > drop_frac_neg) &
                 (plate_scores['median_r2'] < drop_median_r2))
    recommended_drop = plate_scores.index[drop_mask].tolist()

    if verbose:
        print(f'> evaluated {lopo_matrix.shape[0]} genes × '
              f'{lopo_matrix.shape[1]} plates  '
              f'({(~lopo_matrix.isna()).sum().sum():,} (gene, plate) cells)')
        print(f'> recommended drop ({len(recommended_drop)} plates): {recommended_drop}')

    return {'lopo_matrix':      lopo_matrix,
            'plate_scores':     plate_scores,
            'recommended_drop': recommended_drop}


def validate_plate_drop(
    df_raw, MF_features, genes, drop_plates,
    *,
    label_col='logfc_corrected',
    plate_col='MSPlate',
    rf_params=None,
    n_rf_jobs=8,
    seed=0,
    verbose=True,
    ML_Reg_module=None,
):
    """
    For each gene, compare 5-fold CV R² on the full data vs after dropping
    ``drop_plates``. Returns a per-gene table with the delta + sample sizes.

    The CV harness (``ML_Reg_module.run_K_Fold_Xval_Regression``) must be passed
    explicitly so this function isn't tied to a specific path layout.
    """
    from sklearn.ensemble import RandomForestRegressor
    if rf_params is None:
        rf_params = {'n_estimators': 100, 'max_depth': 20,
                     'max_features': 'sqrt', 'min_samples_leaf': 1}
    if ML_Reg_module is None:
        raise ValueError('pass the ML_Reg module so we use the same CV harness as the notebook')

    rows = []
    for gene in tqdm(genes, desc='validate drop', disable=not verbose):
        full = df_raw[df_raw['genes'] == gene]
        if full.empty:
            continue
        kept = full[~full[plate_col].isin(drop_plates)]
        for cond_name, src in [('keep_all', full), ('drop', kept)]:
            ml = (src.groupby('compound')[label_col].mean()
                     .reset_index().rename(columns={label_col: 'label'}))
            ml = pd.merge(MF_features, ml, on='compound').dropna()
            if len(ml) < 10:
                rows.append({'gene': gene, 'condition': cond_name,
                             'n': len(ml), 'r2': float('nan')})
                continue
            try:
                rf = RandomForestRegressor(**rf_params, n_jobs=n_rf_jobs,
                                            random_state=seed)
                _, df_pred = ML_Reg_module.run_K_Fold_Xval_Regression(
                    ml, model=rf, col_to_rm=['compound', 'label'], ID='compound',
                    get_ints=False, v=False, to_impute=None, rm_empty_cols=False,
                )
                r2 = ML_Reg_module.get_reg_metrics_from_preddf(df_pred, v=False)['r2']
            except Exception:
                r2 = float('nan')
            rows.append({'gene': gene, 'condition': cond_name,
                         'n': len(ml), 'r2': r2})

    long = pd.DataFrame(rows)
    if long.empty:
        return pd.DataFrame()
    r2_w = long.pivot(index='gene', columns='condition', values='r2')
    n_w  = long.pivot(index='gene', columns='condition', values='n').rename(
        columns={'keep_all': 'n_keep', 'drop': 'n_drop'})
    out = r2_w.join(n_w)
    out['delta'] = out['drop'] - out['keep_all']
    out = out.sort_values('delta', ascending=True)

    if verbose:
        d = out['delta'].dropna()
        print(f'> mean   Δ R²: {d.mean():+.4f}')
        print(f'> median Δ R²: {d.median():+.4f}')
        print(f'> genes that improve (Δ > 0): {(d > 0).sum()} / {len(d)}')
        print(f'> genes that worsen  (Δ < 0): {(d < 0).sum()} / {len(d)}')

    return out


def cumulative_plate_ablation(
    df_raw, MF_features, genes, drop_order,
    *,
    label_col='logfc_corrected',
    plate_col='MSPlate',
    rf_params=None,
    n_rf_jobs=8,
    seed=0,
    verbose=True,
    ML_Reg_module=None,
):
    """
    For k = 0, 1, …, len(drop_order), drop the first ``k`` plates from
    ``drop_order`` and run 5-fold CV R² per gene. Returns a long-format
    DataFrame with one row per (k, gene): {k, gene, r2, n_compounds, delta,
    plate_dropped_at_this_k}.

    Δ is computed against each gene's k=0 baseline so it tracks the marginal
    impact of cumulatively dropping plates in the supplied order — useful for
    finding the sweet spot before R² plateaus or declines.
    """
    from sklearn.ensemble import RandomForestRegressor
    if rf_params is None:
        rf_params = {'n_estimators': 100, 'max_depth': 20,
                     'max_features': 'sqrt', 'min_samples_leaf': 1}
    if ML_Reg_module is None:
        raise ValueError('pass ML_Reg_module so we use the same CV harness as the notebook')

    def _cv_r2(sub):
        ml = (sub.groupby('compound')[label_col].mean()
                 .reset_index().rename(columns={label_col: 'label'}))
        ml = pd.merge(MF_features, ml, on='compound').dropna()
        if len(ml) < 10:
            return float('nan'), len(ml)
        try:
            rf = RandomForestRegressor(**rf_params, n_jobs=n_rf_jobs, random_state=seed)
            _, df_pred = ML_Reg_module.run_K_Fold_Xval_Regression(
                ml, model=rf, col_to_rm=['compound', 'label'], ID='compound',
                get_ints=False, v=False, to_impute=None, rm_empty_cols=False,
            )
            return ML_Reg_module.get_reg_metrics_from_preddf(df_pred, v=False)['r2'], len(ml)
        except Exception:
            return float('nan'), len(ml)

    rows = []
    for k in tqdm(range(0, len(drop_order) + 1), desc='cumulative drop k',
                  disable=not verbose):
        drop_set = set(drop_order[:k])
        for g in tqdm(genes, desc=f'k={k}', leave=False, disable=not verbose):
            sub = df_raw[(df_raw['genes'] == g) & ~df_raw[plate_col].isin(drop_set)]
            r2, n = _cv_r2(sub)
            rows.append({
                'k': k, 'gene': g, 'r2': r2, 'n_compounds': n,
                'plate_dropped_at_this_k': drop_order[k - 1] if k > 0 else None,
            })

    df = pd.DataFrame(rows)
    baseline = df.loc[df['k'] == 0].set_index('gene')['r2']
    df['delta'] = df['r2'] - df['gene'].map(baseline)
    return df


# --- DEPRECATED 2026-05-19: superseded by compute_R2_for_all_genes.compute_gene_R2 (single source of truth). Commented out pending confirmation of the new path; remove after verifying. ---
# def compute_gene_sar_r2(
#     gene, df_raw, features,
#     *,
#     label_col='logfc',
#     model_class=None,
#     model_params=None,
#     min_compounds=100,
#     n_null=0,
#     n_jobs=8,
#     seed=0,
#     ML_Reg_module=None,
#     verbose=False,
# ):
#     """
#     5-fold cross-validated SAR predictability for one gene.
#
#     Filters ``df_raw`` to the gene, aggregates ``label_col`` per compound (mean
#     across replicates), merges with ``features`` on ``compound``, and runs the
#     project's K-fold CV harness to get an R². Optionally repeats with shuffled
#     labels ``n_null`` times to estimate the mean of the null distribution.
#
#     The returned dict matches the SAR-screen CSV header verbatim, so a caller
#     can do ``writer.writerow(result)`` with no transformation. Skipped genes
#     (``n <= min_compounds``) return NaN R²/nullR² with the actual compound
#     count, so the caller's resume-set still includes them and they don't get
#     retried on the next pass.
#
#     :param str gene: gene symbol to filter ``df_raw['genes']`` on
#     :param df df_raw: must have ``genes``, ``compound``, and ``label_col``
#     :param df features: molecular features keyed by ``compound``
#     :param str label_col: which column to predict (e.g. ``'logfc'`` or ``'logfc_corrected'``)
#     :param type model_class: e.g. ``RandomForestRegressor``; instantiated fresh per call
#     :param dict model_params: kwargs for the model constructor
#     :param int min_compounds: skip if compounds-after-merge ≤ this
#     :param int n_null: label-shuffle permutations for null R²; 0 = skip
#     :param int n_jobs: passed as ``n_jobs`` to the model
#     :param int seed: passed as ``random_state`` to the model
#     :param module ML_Reg_module: project's CV harness, passed in to avoid hard imports
#     :return dict: ``{'gene', 'R2', 'nullR2', 'n'}``
#     """
#     if model_class is None:
#         raise ValueError('pass model_class (e.g. RandomForestRegressor)')
#     if ML_Reg_module is None:
#         raise ValueError('pass ML_Reg_module so we use the same CV harness as the notebook')
#     if model_params is None:
#         model_params = {}
#
#     sub = df_raw[df_raw['genes'] == gene]
#     if sub.empty:
#         return {'gene': gene, 'R2': float('nan'), 'nullR2': float('nan'), 'n': 0}
#
#     agg = (sub.groupby('compound')[label_col].mean()
#               .reset_index()
#               .dropna(subset=[label_col])
#               .rename(columns={label_col: 'label'}))
#
#     ML_data = pd.merge(features, agg, on='compound').dropna()
#     n = len(ML_data)
#
#     if n <= min_compounds:
#         if verbose:
#             print(f'  [skip] {gene}: only {n} compounds (min_compounds={min_compounds})')
#         return {'gene': gene, 'R2': float('nan'), 'nullR2': float('nan'), 'n': n}
#
#     def _new_model():
#         # fresh instance per call so RF/XGB internal state never leaks between fits
#         return model_class(**{**model_params, 'n_jobs': n_jobs, 'random_state': seed})
#
#     _, df_pred = ML_Reg_module.run_K_Fold_Xval_Regression(
#         ML_data, model=_new_model(),
#         col_to_rm=['compound', 'label'], ID='compound',
#         get_ints=False, v=False, to_impute=None, rm_empty_cols=False,
#     )
#     R2 = ML_Reg_module.get_reg_metrics_from_preddf(df_pred, v=False)['r2']
#
#     null_R2 = float('nan')
#     if n_null > 0:
#         rng = np.random.default_rng(seed)
#         nulls = []
#         for _ in range(n_null):
#             shuffled = ML_data.copy()
#             shuffled['label'] = rng.permutation(shuffled['label'].values)
#             _, df_pred_null = ML_Reg_module.run_K_Fold_Xval_Regression(
#                 shuffled, model=_new_model(),
#                 col_to_rm=['compound', 'label'], ID='compound',
#                 get_ints=False, v=False, to_impute=None, rm_empty_cols=False,
#             )
#             nulls.append(ML_Reg_module.get_reg_metrics_from_preddf(df_pred_null, v=False)['r2'])
#         null_R2 = float(np.mean(nulls))
#
#     if verbose:
#         print(f'  {gene}: R²={R2:.3f}  null={null_R2:.3f}  n={n}')
#
#     return {'gene': gene, 'R2': float(R2), 'nullR2': null_R2, 'n': n}


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Autoresearch progress plot (Karpathy-style)
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

def plot_autoresearch_progress(
    jsonl_path,
    *,
    metric_name=None,
    higher_is_better=True,
    title=None,
    annotate_kept=True,
    annotate_max_chars=40,
    figsize=(14, 7),
    save_path=None,
    ax=None,
):
    """
    Karpathy-style autotune-progress plot for an autoresearch run.

    X-axis = experiment index (0..N as they appear in the JSONL log).
    Y-axis = the run's optimisation metric.
    Light-grey dots = discarded experiments (didn't beat the running best).
    Green dots      = kept improvements (new champion at that index).
    Green line      = running best.
    Optional rotated text labels per kept improvement showing its ``desc``.

    :param str/Path jsonl_path: path to autoresearch.jsonl (one rec per line).
    :param str metric_name: which key to plot on Y (e.g. ``'mean_r2'``,
        ``'pr_auc'``). Defaults to each rec's ``metric_name`` field, or the
        most common ``metric_name`` across the log if absent.
    :param bool higher_is_better: True for accuracy-style metrics, False for
        losses (validation BPB, RMSE).
    :param str title: figure title; defaults to a one-liner with N + N_kept.
    :param bool annotate_kept: if True, rotate the kept point's ``desc`` next
        to it. Set False for very long runs.
    :param int annotate_max_chars: truncate long descs to this many chars.
    :return: ``(fig, ax)``.
    """
    import json
    import matplotlib.pyplot as plt
    from collections import Counter
    from pathlib import Path

    jsonl_path = Path(jsonl_path)
    if not jsonl_path.exists():
        raise FileNotFoundError(f'no autoresearch log at {jsonl_path}')

    recs = []
    with open(jsonl_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                recs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    if not recs:
        raise ValueError(f'autoresearch log at {jsonl_path} is empty')

    # auto-pick metric_name if not supplied
    if metric_name is None:
        names = [r.get('metric_name') for r in recs if r.get('metric_name')]
        if not names:
            raise ValueError(
                'no metric_name in any rec; pass metric_name= explicitly')
        metric_name = Counter(names).most_common(1)[0][0]

    metrics = [r.get(metric_name) for r in recs]
    # running best computed afresh — robust to missing _kept_as_best flags.
    running_best = []
    kept_idx = []
    best = -float('inf') if higher_is_better else float('inf')
    is_better = (lambda x, b: x is not None and np.isfinite(x) and x > b) \
                if higher_is_better else \
                (lambda x, b: x is not None and np.isfinite(x) and x < b)
    for i, m in enumerate(metrics):
        if is_better(m, best):
            best = m
            kept_idx.append(i)
        running_best.append(best if np.isfinite(best) else float('nan'))

    if ax is None:
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.figure

    xs = np.arange(len(recs))
    valid_mask = np.array([m is not None and np.isfinite(m) for m in metrics])
    discarded_mask = valid_mask.copy()
    discarded_mask[kept_idx] = False

    ax.scatter(xs[discarded_mask],
               np.asarray(metrics, dtype=float)[discarded_mask],
               s=18, color='#cccccc', alpha=0.6, edgecolor='none',
               label='Discarded', zorder=1)
    ax.scatter(xs[kept_idx],
               np.asarray(metrics, dtype=float)[kept_idx],
               s=70, color='#2ca870', edgecolor='#1d6a45', linewidth=1.0,
               label='Kept', zorder=3)
    ax.plot(xs, running_best, color='#2ca870', linewidth=1.5, alpha=0.85,
            label='Running best', zorder=2)

    if annotate_kept:
        for i in kept_idx:
            desc = (recs[i].get('desc') or recs[i].get('id') or '')
            if len(desc) > annotate_max_chars:
                desc = desc[:annotate_max_chars - 1] + '…'
            ax.annotate(
                desc, xy=(i, metrics[i]),
                xytext=(4, 4), textcoords='offset points',
                rotation=45, ha='left', va='bottom',
                fontsize=7, color='#1d6a45', alpha=0.9, zorder=4,
            )

    ax.set_xlabel('Experiment #')
    direction = '(higher is better)' if higher_is_better else '(lower is better)'
    ax.set_ylabel(f'{metric_name}  {direction}')
    if title is None:
        title = (f'Autoresearch progress: {len(recs)} experiments, '
                 f'{len(kept_idx)} kept improvements')
    ax.set_title(title)
    ax.legend(loc='best', frameon=False)
    ax.grid(True, alpha=0.25)
    fig.tight_layout()

    if save_path:
        fig.savefig(save_path, dpi=150, bbox_inches='tight')

    return fig, ax


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Dropbox access — rclone on the cluster (the remote + path mapping of MS_ML)
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

def dbx_target(path, remote='dropbox:', prefix=None):
    """
    The rclone target of a config path, or None for a local path.

    The Dropbox paths in the config are the laptop paths of its Dropbox client. A path under `prefix`
    (config DROPBOX_LOCAL_ROOT) maps to `remote` + the rest of the path, as in MS_ML:
    '/mnt/c/Users/gtamo/Serac Biosciences Dropbox/Serac_team/x' -> 'dropbox:Serac_team/x'.
    prefix=None (backend 'local') or a path outside `prefix` gives None. Repeated '/' count as one,
    because config paths are often joined into '...15_ML//x'.
    """
    import re
    path, prefix = re.sub('/+', '/', str(path)), prefix and re.sub('/+', '/', str(prefix))
    return remote + path[len(prefix):].lstrip('/') if prefix and path.startswith(prefix) else None


def _rclone(*args, data=None):
    """Run `rclone <args>` with `data` on stdin and return its stdout (bytes); raise OSError with rclone's message."""
    import subprocess
    out = subprocess.run(['rclone', *args], input=data, capture_output=True)
    if out.returncode:
        raise OSError(f"rclone {' '.join(args)} failed: {out.stderr.decode(errors='replace').strip()}")
    return out.stdout


def dbx_open(path, remote='dropbox:', prefix=None):
    """
    Open a config path for reading. A Dropbox path (see dbx_target) streams with `rclone cat` into an
    io.BytesIO, so nothing goes to the local disk; a local path is returned as it is. Both go straight
    to pd.read_csv / pd.read_parquet. Read the BytesIO one time only: a second read starts at its end.
    """
    import io
    target = dbx_target(path, remote, prefix)
    return io.BytesIO(_rclone('cat', target)) if target else path


def dbx_glob(directory, pattern='*', remote='dropbox:', prefix=None):
    """
    Sorted paths of the items in `directory` whose names match the glob `pattern`. A pattern that ends
    in '/' matches folders only, e.g. '[0-9]*/' -> the date-named tranche folders. A Dropbox folder is
    listed with one `rclone lsf` (~1 s); the paths keep the config form, so dbx_open reads them.
    A missing folder raises an error (rclone: OSError, local: FileNotFoundError).
    """
    import fnmatch
    target = dbx_target(directory, remote, prefix)
    names = (_rclone('lsf', target).decode().splitlines() if target   # rclone ends a folder name with '/'
             else [n + ('/' if os.path.isdir(os.path.join(directory, n)) else '') for n in os.listdir(directory)])
    return sorted(f"{str(directory).rstrip('/')}/{n.rstrip('/')}" for n in names if fnmatch.fnmatch(n, pattern))


def dbx_push(src, path, remote='dropbox:', prefix=None):
    """
    Write a DataFrame (as the extension of `path` tells: .csv or .parquet, no index) or bytes to a config
    path. A Dropbox path uploads with `rclone rcat` (rclone makes the parent folders); a local path is
    written to the disk (parent folders made). CAUTION: a Dropbox path writes into the company Dropbox.
    """
    import io
    if isinstance(src, pd.DataFrame):
        buf = io.BytesIO()
        {'.csv': src.to_csv, '.parquet': src.to_parquet}[os.path.splitext(str(path))[1].lower()](buf, index=False)
        src = buf.getvalue()
    target = dbx_target(path, remote, prefix)
    if target:
        _rclone('rcat', target, data=src)
    else:
        os.makedirs(os.path.dirname(str(path)) or '.', exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(src)


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# RDS access — the Px tables in PostgreSQL (px-seracbio-prod)
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

def rds_query(query, host, database='postgres', cred_file='~/.px_db_password', ca_bundle='global-bundle.pem'):
    """
    Read the result of one SQL query on the Px database into a DataFrame, in a read-only session with a
    verified TLS certificate (the session cannot write). COPY streams the result as CSV, and pandas parses
    it as it parses the Dropbox exports. The p-values are plain decimals (no exponent), so the parse is
    'round_trip': the default parser cuts a decimal after ~17 digits and reads every p < ~1e-17 as 0.
    `query` is SQL text (a trailing ';' is dropped) or a psycopg2.sql.Composable.
    `cred_file` holds one line user:password.
    """
    import io, psycopg2
    from psycopg2 import sql
    if not isinstance(query, sql.Composable):
        query = sql.SQL(query.strip().rstrip(';'))
    with open(os.path.expanduser(cred_file)) as fh:
        user, password = fh.read().strip().split(':', 1)
    conn = psycopg2.connect(host=host, port=5432, dbname=database, user=user, password=password,
                            sslmode='verify-full', sslrootcert=os.path.expanduser(ca_bundle), connect_timeout=10)
    try:
        conn.set_session(readonly=True)
        buf = io.BytesIO()
        with conn.cursor() as cur:
            cur.copy_expert(sql.SQL('COPY ({}) TO STDOUT WITH CSV HEADER').format(query), buf)
    finally:
        conn.close()
    buf.seek(0)
    return pd.read_csv(buf, float_precision='round_trip')


def rds_table(table, host, database='postgres', cred_file='~/.px_db_password', ca_bundle='global-bundle.pem'):
    """
    Read one table of the Px database into a DataFrame: rds_query of SELECT * on the quoted table name.
    COPY streams the table at ~34 MB/s over the VPN (~3.4 min for px_fbx_measure). The tables keep the
    export columns, with the numbers stored as text.
    """
    from psycopg2 import sql
    return rds_query(sql.SQL('SELECT * FROM public.{}').format(sql.Identifier(table)), host, database, cred_file, ca_bundle)


def ms_score_rows(measure):
    """
    The MSSCORE rows of an FBX measure table: the significant, down-regulated rows, with
    ms_score = -log10(pvalue) * -logfc (not clipped). This is the formula of the platform's MSSCORE
    exports: it gives their rows and values (to ~1e-13) where the measure and the export share an analysis.
    """
    ms = measure.loc[(measure['significant'] == 1) & (measure['logfc'] < 0),
                     ['uniquecontrast', 'plate', 'genes', 'pg', 'logfc', 'pvalue']]
    return (ms.assign(ms_score=-np.log10(ms['pvalue']) * -ms['logfc'])
              .drop(columns=['logfc', 'pvalue']).reset_index(drop=True))


def cdd_px_sources(protocol, vault=7108, token_file='~/.cdd_token'):
    """
    Read the ``Source`` and ``Date`` readouts of a CDD proteomics protocol (config ``CDD_PX_PROTOCOL``:
    'MSData - Proteomics activities'), one row per protocol row, with the batch and the plate that the row
    describes. GET requests only, through the ``~/CDD_Vault_API`` helpers (Px_interface.py puts them on
    sys.path). The token stays in the session and is never printed. The same function as in MS_ML.

    :param int protocol: CDD protocol id.
    :param int vault: CDD vault id (config ``CDD_VAULT``).
    :param str token_file: one-line CDD token file (config ``CDD_TOKEN_FILE``).
    :return: df with ``molecule_batch_identifier``, ``plate``, ``source`` (upper-cased: SERAC / BMS / EVOTEC)
             and ``date`` (a batch date that the upload file gives a group of plates, read from the text
             ``dd.mm.yyyy``; NaT when it is missing).
    """
    from get_library import load_token, make_session
    from get_protocol_data import protocol_rows, readout_names
    s = make_session(load_token(token_file))
    rid = {name: str(i) for i, name in readout_names(s, vault, protocol).items()}
    cols = {'molecule_batch_identifier': 'Molecule-Batch ID', 'plate': 'MSPlate', 'source': 'Source', 'date': 'Date'}
    out = pd.DataFrame([{k: ((r.get('readouts') or {}).get(rid[n]) or {}).get('value') for k, n in cols.items()}
                        for r in protocol_rows(s, vault, protocol)], columns=list(cols))
    return out.assign(source=out['source'].astype('string').str.strip().str.upper(),
                      date=pd.to_datetime(out['date'], format='%d.%m.%Y', errors='coerce'))


def cdd_pair_value(exp, cdd, col, agg, batch_col='MoleculeBatchID', plate_col='MSPlate'):
    """
    Give each experiment the CDD ``col`` value of its (batch, plate) pair, as ``agg`` of the CDD rows of
    the pair (``'max'`` for the date). When the plate name differs from the CDD one, use the Pw plate that
    the name holds (``DGN_A1_Pw150`` -> ``Pw150``, ``Pw144VMBIND`` -> ``Pw144``), then the DG plate at the
    start of the name (``DG45VDA01KO`` / ``DG45VD_A01_KO`` -> ``DG45_A01``, ``DG38_A01_Pw193`` -> ``DG38_A01``;
    user decision 2026-12-09: CDD lists the batch of a DG validation experiment only on its primary DG plate,
    and lists some batches of a DG primary plate only under the DG name). An experiment with no pair gets NaN. There is no batch-only fallback: a batch that Evotec screened can come back on a Serac plate
    that CDD does not list yet, and the batch would then give it the wrong value. The function of MS_ML, plus
    the DG plate (MS_ML has only the Pw plate).

    :param df exp: one row per experiment, with ``batch_col`` and ``plate_col``.
    :param df cdd: :func:`cdd_px_sources` output.
    :param str col: the CDD column to give: ``source`` or ``date``.
    :param agg: how the CDD rows of one pair combine (a function or a pandas aggregation name).
    :param str batch_col: batch id column (``SRB-XXXXXXX-NNN``).
    :param str plate_col: plate name column.
    :return: Series of values, on the index of ``exp``.
    """
    pair = cdd.groupby(['molecule_batch_identifier', 'plate'])[col].agg(agg)
    find = lambda plates: pd.Series(list(zip(exp[batch_col], plates)), index=exp.index, dtype=object).map(pair)
    name = exp[plate_col].astype(str)
    dg = name.str.extract(r'^(DG\d+)(?:VD)?_?([A-H]\d{2})')
    return (find(exp[plate_col]).fillna(find(name.str.extract(r'(Pw\d+)', expand=False)))
            .fillna(find(dg[0].str.cat(dg[1], sep='_'))))


def fbx_dates(px_dates, report=None, cdd=None, verbose=True):
    """
    Date each FBX experiment of the Px database (``DATA.load_rds_fbx``). The database has no date, and
    ``PX_DATES`` (``build_px_archive``, 2026-10-21) dates only the experiments of the last Dropbox build, by
    their tranche day (the Dropbox export day). With ``cdd``, an experiment that ``PX_DATES`` does not date
    takes the CDD ``Date`` of its (batch, plate) pair (:func:`cdd_pair_value`; the latest day when the pair
    has several). The CDD ``Date`` is a batch date: the CDD upload files give one value to a group of plates,
    so it is neither the screen day nor the export day (2026-05-19 covers the plates of the tranches
    2026-06-16 to 2026-07-14). The same function as in MS_ML.

    :param str px_dates: ``PX_DATES`` csv (``uniquecontrast``, ``date``, ``source``); its FBX rows with a date count.
    :param df report: REPORT rows (``uniquecontrast``, ``srbnumber``, ``plate``) of the experiments to date.
    :param df cdd: :func:`cdd_px_sources` frame (``molecule_batch_identifier``, ``plate``, ``date``);
                   None = ``PX_DATES`` only.
    :param bool verbose: print the counts.
    :return: dict ``uniquecontrast`` -> ``'YYYY-MM-DD'``.
    """
    d = pd.read_csv(px_dates, dtype=str)
    d = d[d['source'] == 'FBX'].dropna(subset=['date']).drop_duplicates('uniquecontrast')
    uc2date = dict(zip(d['uniquecontrast'], d['date']))
    if cdd is None:
        return uc2date
    rep = report[~report['uniquecontrast'].isin(uc2date)].drop_duplicates('uniquecontrast')
    found = pd.to_datetime(cdd_pair_value(rep, cdd, 'date', 'max', batch_col='srbnumber', plate_col='plate')).dropna()
    if verbose:
        print(f'> FBX dates: {len(uc2date):,} experiments from PX_DATES + {len(found):,} from the CDD Date readout')
    return uc2date | dict(zip(rep.loc[found.index, 'uniquecontrast'], found.dt.strftime('%Y-%m-%d')))
