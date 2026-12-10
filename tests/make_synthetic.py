"""Generate a small synthetic fixture mirroring the real Px data schema, for fast
testing of python/Px_interface.py without loading the 24.6M-row real df_raw.

Writes to <repo>/tmp by default:
  df_raw.parquet, MS.parquet, gene_sar.csv,
  fbx/<date>/<date>_FBX_{MEASURE,MSSCORE,REPORT}.csv   (2 tranches),
  serac_lib.csv, clean_proteomics.csv, px_2026052*_cddvault.csv, px_2026052*_db.csv,
  config.yaml   (minimal, relative paths -> the files above; no real values).
add_validation_dir(out_rel) adds validation/<date>/ folders shaped like the real VALIDATION_DIR exports.

All IDs are fake (C_/G_/PG_), SMILES are public (CCO); only real *headers* informed
the schema. Run from the repo root:  python tests/make_synthetic.py [--out tmp]
"""
import os, itertools, argparse, json
import numpy as np
import pandas as pd
import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# shared dimensions — kept small so the whole DATA + combine_datasets flow runs in ~2s
N_GENE       = 300
GENES        = [f'G_{i:05d}' for i in range(N_GENE)]
PG_OF        = {g: f'PG_{i:05d}' for i, g in enumerate(GENES)}
COMPOUNDS    = [f'SRB-{i:07d}' for i in range(40)]   # real 'SRB-' format so the get_iface filter passes
PLATES       = [f'Pw{i:02d}' for i in range(4)]
# validation plates (suffix WT/MLN/KO) -> "validation" sub-block, unticked; shared stems (Pw10*, Pw11*)
# render side by side per stem in WT/MLN/KO order. MLN listed first below to prove the JS re-orders it.
VAL_PLATES   = ['Pw10MLN', 'Pw10WT', 'Pw10KO', 'Pw11KO', 'Pw11WT']
PLATES      += VAL_PLATES
ACTS         = ['High (>25)', 'Medium (11-25)', 'Low (2-10)', 'Single (1)', 'Silent']
FBX_TRANCHES = ['20260601', '20260616']
P            = 'MSData - Proteomics activities: '   # prefixed-export column prefix


def make_df_raw_ms(out, rng):
    df = pd.DataFrame(itertools.product(COMPOUNDS, PLATES, GENES),
                      columns=['compound', 'MSPlate', 'genes'])
    df['batch'] = '001'
    df['MoleculeBatchID'] = df['compound'] + '-' + df['batch']
    # plate-specific uniquecontrast (matches the FBX convention '{c}.{batch}.{plate}_vs_DMSO') so a
    # compound tested on several plates keeps one row per plate — needed for same-stem validation plates.
    df['uniquecontrast'] = (df['MoleculeBatchID'].str.replace('-', '.', regex=False)
                            + '.' + df['MSPlate'] + '_vs_DMSO')
    df['pg'] = df['genes'].map(PG_OF)
    df['logfc'] = rng.normal(0, 1.5, len(df))
    df['pvalue'] = rng.uniform(1e-6, 1.0, len(df))
    df['adjpval'] = np.minimum(df['pvalue'] * rng.uniform(1, 5, len(df)), 1.0)
    df['significant'] = ((df['pvalue'] < 0.05) & (df['logfc'].abs() > 1)).astype(float)
    # deterministic validation cases for QA/demo of stem completion (SRB-0000006 on gene G_00000):
    #   * Pw10 stem: significant-down in WT & MLN; measured but NOT significant in KO
    #     -> stem completion must ADD the Pw10KO volcano (gene shown in the insignificant zone).
    #   * Pw11 stem: the compound is never run on Pw11KO (rows dropped below)
    #     -> that condition must be OMITTED (no fabricated volcano).
    _g0, _c6 = GENES[0], COMPOUNDS[6]
    _sig = (df['compound'] == _c6) & (df['genes'] == _g0) & (df['MSPlate'].isin(['Pw10WT', 'Pw10MLN', 'Pw11WT']))
    df.loc[_sig, ['logfc', 'pvalue', 'adjpval', 'significant']] = [-2.5, 1e-5, 1e-4, 1.0]
    _nsk = (df['compound'] == _c6) & (df['genes'] == _g0) & (df['MSPlate'] == 'Pw10KO')
    df.loc[_nsk, ['logfc', 'pvalue', 'adjpval', 'significant']] = [0.2, 0.6, 0.8, 0.0]
    #   * Primary screen: a strong significant-down hit on the broad (non-validation) plate Pw00
    #     -> primary-screen attach must flag that row is_primary and link it into the Pw10/Pw11 stems.
    _prm = (df['compound'] == _c6) & (df['genes'] == _g0) & (df['MSPlate'] == 'Pw00')
    df.loc[_prm, ['logfc', 'pvalue', 'adjpval', 'significant']] = [-6.0, 1e-6, 1e-5, 1.0]
    #   * A silent compound (the last one): no significant gene on any plate
    #     -> the Compound tab shows its batch as one "-" row with its 9 volcanoes (2026-12-09).
    df.loc[df['compound'] == COMPOUNDS[-1], 'significant'] = 0.0
    df = df[~((df['compound'] == _c6) & (df['MSPlate'] == 'Pw11KO'))].reset_index(drop=True)
    df = df[['MoleculeBatchID', 'MSPlate', 'genes', 'pg', 'logfc', 'pvalue',
             'adjpval', 'significant', 'uniquecontrast', 'compound', 'batch']]
    df.to_parquet(os.path.join(out, 'df_raw.parquet'), index=False)

    MS = pd.DataFrame([(c, float(rng.randint(0, 60)), o, rng.choice(ACTS),
                        pd.to_datetime(o.replace('MS', '')))
                       for o in ['MS20260429', 'MS20260520', 'MS20260529'] for c in COMPOUNDS],
                      columns=['compound', 'ndown', 'origin', 'activity', 'date'])
    MS.to_parquet(os.path.join(out, 'MS.parquet'), index=False)


def make_fbx_gene_sar(out, rng):
    gsub = GENES[:60]
    rid = itertools.count(1)
    for ti, date in enumerate(FBX_TRANCHES):
        d = os.path.join(out, 'fbx', date); os.makedirs(d, exist_ok=True)
        comps  = [f'SRB-{9000000 + ti*1000 + i:07d}' for i in range(12)]   # SRB-, disjoint per tranche
        plates = [f'Pw{ti}{p}' for p in range(2)]
        exps = [(f'{c}.001.{pl}_vs_DMSO', f'{c}-001', c, pl) for c in comps for pl in plates]
        rep = pd.DataFrame([{
            'id': next(rid), 'uniquecontrast': uc, 'srbnumber': srb, 'source': 'synthetic',
            'cell_line': 'HEK293', 'condition': 'WT', 'time': 24, 'concentration': 1.0,
            'controls': np.nan, 'plate': pl, 'nr_down': int(rng.randint(0, 40)),
            'activity': rng.choice(ACTS)} for uc, srb, c, pl in exps])
        meas, msc = [], []
        for uc, srb, c, pl in exps:
            for g in gsub:
                lf, pv = float(rng.normal(0, 1.5)), float(rng.uniform(1e-6, 1))
                meas.append({'id': next(rid), 'pg': PG_OF[g], 'genes': g, 'uniquecontrast': uc,
                             'logfc': lf, 'pvalue': pv, 'adjpval': float(min(pv * rng.uniform(1, 5), 1.0)),
                             'significant': int(pv < 0.05 and abs(lf) > 1), 'plate': pl})
                # realistic MS score: bottom-heavy cluster (most 0-25) with a rare high outlier,
                # so the auto z-axis range mimics real data (~0-210) instead of a flat 0-100.
                _ms = float(min(rng.uniform(150, 210) if rng.uniform() < 0.02 else rng.exponential(12), 212))
                msc.append({'id': next(rid), 'uniquecontrast': uc, 'plate': pl, 'genes': g, 'pg': PG_OF[g],
                            'ms_score': _ms, 'ms_score_percent': float(rng.uniform(0, 1)),
                            'activity': rng.choice(ACTS), 'association_score': float(rng.uniform(0, 1)),
                            'genetic_score': float(rng.uniform(0, 1)), 'literature_score': float(rng.uniform(0, 1))})
        pd.DataFrame(meas).to_csv(os.path.join(d, f'{date}_FBX_MEASURE.csv'), index=False)
        pd.DataFrame(msc).to_csv(os.path.join(d, f'{date}_FBX_MSSCORE.csv'), index=False)
        rep.to_csv(os.path.join(d, f'{date}_FBX_REPORT.csv'), index=False)

    pd.DataFrame({
        'gene': GENES, 'R2': rng.uniform(0, 0.6, N_GENE), 'nullR2': rng.uniform(0, 0.1, N_GENE),
        'n': rng.randint(20, 500, N_GENE), 'pearson_r': rng.uniform(-1, 1, N_GENE),
        'pearson_p': rng.uniform(0, 1, N_GENE), 'spearman_r': rng.uniform(-1, 1, N_GENE),
        'spearman_p': rng.uniform(0, 1, N_GENE),
    }).to_csv(os.path.join(out, 'gene_sar.csv'), index=False)


def make_sources_config(out, out_rel, rng):
    cmp2mbid = {c: f'{c}-001' for c in COMPOUNDS}
    n = len(COMPOUNDS)
    pd.DataFrame({
        'compound': COMPOUNDS, 'smiles': ['CCO'] * n,        # public SMILES (ethanol)
        'Px_repetition(yes/no)':       rng.choice(['yes', 'no', ''], n),
        'Px_validated_WT(yes/no)':     rng.choice(['yes', 'no', ''], n),
        'Px_Ligase_dependent(yes/no)': rng.choice(['yes', 'no', ''], n),
        'Px_NameLigase_dependent':     rng.choice(['CRBN', 'VHL', ''], n),
        'Px_Target_info': '',
        # half the compounds carry a fake target ('<gene> degrader'); '' -> NaN on read
        'Px_Target_interest': [f'{GENES[i]} degrader' if i % 2 == 0 else '' for i in range(n)],
    }).to_csv(os.path.join(out, 'serac_lib.csv'), index=False)

    def src(comps, prefixed):
        pre  = P if prefixed else ''
        bcol = 'Batch Molecule-Batch ID' if prefixed else 'Molecule-Batch ID'
        ccol = (P + 'Concentration (uM)') if prefixed else 'Concentration'
        # validation-plate experiments are never 'Silent' (Silent rows get dropped downstream),
        # so the grouped WT/MLN/KO volcanoes always survive for the demo/QA. The QA compound's
        # primary-screen hit (SRB-0000006 on Pw00) is likewise forced non-Silent so it stays in
        # compounds_df and the primary-screen attach takes the "mark existing hit" path.
        return pd.DataFrame([{
            bcol: cmp2mbid[c], pre + 'MSPlate': pl, ccol: float(rng.choice([0.1, 1.0, 10.0])),
            pre + 'Cmpd Activity': ('Low (2-10)' if (pl in VAL_PLATES or (c == COMPOUNDS[6] and pl == 'Pw00'))
                                    else rng.choice(ACTS)),
            pre + 'Nr. Down': int(rng.randint(0, 40)),
            pre + 'Cell line': 'HEK293', pre + 'Sample Condition': 'WT',
        } for c in comps for pl in PLATES])

    src(COMPOUNDS,      True ).to_csv(os.path.join(out, 'clean_proteomics.csv'), index=False)
    src(COMPOUNDS[:20], True ).to_csv(os.path.join(out, 'px_20260520_cddvault.csv'), index=False)
    src(COMPOUNDS[20:], False).to_csv(os.path.join(out, 'px_20260529_cddvault.csv'), index=False)
    pd.DataFrame({'MSPlate': ['Pw02'] + VAL_PLATES}).to_csv(os.path.join(out, 'px_20260520_db.csv'), index=False)
    pd.DataFrame({'MSPlate': ['Pw03']}).to_csv(os.path.join(out, 'px_20260529_db.csv'), index=False)
    # contaminants list (only 'Molecule Name' is read); fake compounds from the synthetic set
    pd.DataFrame({'Molecule Name': COMPOUNDS[2:5]}).to_csv(os.path.join(out, 'contaminants.csv'), index=False)

    # gene degradation research: a list of one record per gene (keyed by gene_name)
    research = [{
        'gene_name': g,
        'target_class': str(rng.choice(['kinase', 'ligase', 'transcription factor', 'other'])),
        'confidence': str(rng.choice(['High', 'Med', 'Low'])),
        'depmap_dependency': str(rng.choice(['Selective', 'Non-essential', 'Essential'])),
        'biology_rationale': 'synthetic rationale',
        'degrader_feasibility': str(rng.choice(['High', 'Medium', 'Low'])),
        'degrader_vs_inhibitor_rationale': 'synthetic',
        'existing_degraders': str(rng.choice(['none', 'preclinical'])),
        'lof_therapeutic_benefit': 'synthetic',
        'opentargets_top_indications': 'synthetic indication',
        'safety_flags': 'none',
        'sources': ['synthetic'],
    } for g in GENES]
    json.dump(research, open(os.path.join(out, 'gene_research.json'), 'w'))

    # OpenTargets cache: only target_symbol / overall_score / therapeutic_areas are read downstream
    AREAS = ['cancer or benign tumor', 'hematologic disease', 'cardiovascular disease',
             'immune system disease', 'nervous system disease', 'nutritional or metabolic disease']
    pd.DataFrame({
        'target_symbol': GENES,
        'overall_score': rng.uniform(0, 1, N_GENE),
        'therapeutic_areas': [rng.choice(AREAS) for _ in GENES],
    }).to_parquet(os.path.join(out, 'ot_cache.parquet'), index=False)
    # pharma patent / BMS pipeline gene lists (subsets of GENES) -> disease_area pharma/BMS tags
    pd.DataFrame({'gene': GENES[:10]}).to_csv(os.path.join(out, 'pharma_patent.csv'), index=False)
    pd.DataFrame({'hgnc_symbol': GENES[10:18]}).to_csv(os.path.join(out, 'bms_genes.csv'), index=False)
    # hot targets, the real columns: one lower-case name, one gene outside the panel
    pd.DataFrame({'genes_ori': ['G0', GENES[20], GENES[21], 'g_00030', 'G_99999'],
                  'genes': [GENES[0], GENES[20], GENES[21], 'g_00030', 'G_99999']}
                 ).to_csv(os.path.join(out, 'hot_targets.csv'), index=False)

    rel = lambda f: os.path.join(out_rel, f)
    # minimal config: only the keys Px_interface reads, all paths relative to repo root
    cfg = {
        'DFRAW_PATH': rel('df_raw.parquet'), 'MS_PATH': rel('MS.parquet'),
        'FBX_DIR': rel('fbx'), 'GENE_SAR_OUT': rel('gene_sar.csv'),
        'CHEMLIB_OVERWRITE': False, 'CHEMLIB_PATH': rel('serac_lib.csv'),
        'CLEAN_PROTEOMICS_PATH': rel('clean_proteomics.csv'),
        'PX_20260520_CDDVAULT': rel('px_20260520_cddvault.csv'),
        'PX_20260529_CDDVAULT': rel('px_20260529_cddvault.csv'),
        'PX_20260520_DB': rel('px_20260520_db.csv'),
        'PX_20260529_DB': rel('px_20260529_db.csv'),
        'PLATE_DATE_OVERRIDES': {},
        'CONTROLS': COMPOUNDS[:2],                     # fake control compounds
        'CONTAMINANTS': rel('contaminants.csv'),
        'GENE_RESEARCH': rel('gene_research.json'),
        'OT_CACHE': rel('ot_cache.parquet'),
        'PHARMA_PATENT_CSV': rel('pharma_patent.csv'),
        'BMS_GENES': rel('bms_genes.csv'),
        'HOT_TARGETS': rel('hot_targets.csv'),         # Compound tab Targets toggle
        'PHARMA_R2_CUTOFF': 0.08,
        'IFACE_DIR': rel('interface'),
        'IFACE_OVERWRITE': True,
        'ACTIVE_C': '#008bfb',                         # 'pharma' dot colour
        'BMS_C': '#BA09D9',                            # 'BMS' dot colour
        'GENE_SIZE_BUCKETS': [5, 7, 9, 11, 13, 16],    # non-default -> proves config->interface plumbing
        'GENE_RING_PX': 5,                             # non-default ring thickness -> proves plumbing
        'Z_FIT_PAD': 0.08,                             # non-default z-axis margin -> proves plumbing
        'PUBLISH_DEV_URL': 'https://host.example/dev/Px_interface/',   # its path reaches the page (DEV tag)
        'COMPOUND_TABLE_PAGE_SIZE': 50,                # non-default rows per page -> proves plumbing
        'SRB_PNG_DIR': rel('srb_png'),                 # no real PNGs -> RDKit-render from CCO smiles
    }
    yaml.safe_dump(cfg, open(os.path.join(out, 'config.yaml'), 'w'), sort_keys=False)


def add_validation_dir(out_rel, seed=7):
    """Add a VALIDATION_DIR to a fixture made by main(out_rel): two date folders shaped like the real
    JSC_Demo exports — no FBX_ prefix, no plate column (the plate sits in the contrast) and a per-target
    MSSCORE with no contrast. The later folder re-exports one contrast of the earlier one (logfc 3.0),
    adds new plates, and holds a contrast with no plate in its name. The earlier folder holds a primary
    reference on the FBX plate Pw00. Every contrast has the target 'G_00000;G_00001'. The later folder
    also holds a second batch (002) of one compound on a new plate (Pw22VD), where both target genes are
    not significant (a negative validation result). Each report row also has the Compound tab report columns
    (wt .. shared, next_step, comment, as in px_fbx_glues_report). Sets VALIDATION_DIR in <out_rel>/config.yaml."""
    out, rng, rid = os.path.join(REPO_ROOT, out_rel), np.random.RandomState(seed), itertools.count(1)
    vdir = os.path.join(out, 'validation')
    dot = lambda c: c.replace('-', '.')
    cuc = lambda c, tail, b='001': f'{dot(c)}.{b}_vs_{dot(c)}.{b}_complement_{tail}'
    c7, c8 = COMPOUNDS[7], COMPOUNDS[8]
    folders = {('20260620', '20260620'): [(c7, cuc(c7, 'Pw20VD_WT'), 'WT'), (c7, cuc(c7, 'Pw20VD_KO'), 'KO'),
                                          (c7, cuc(c7, 'Pw00'), '')],
               ('20260625', '202606025'): [(c7, cuc(c7, 'Pw20VD_WT'), 'WT'),   # re-export: the newer copy wins
                                           (c8, cuc(c8, 'Pw21VD_WT'), 'WT'), (c8, cuc(c8, 'Pw21VD_KO'), 'KO'),
                                           (c8, cuc(c8, 'Pw22VD_WT', '002'), 'WT'), (c8, cuc(c8, 'Pw22VD_KO', '002'), 'KO'),
                                           (c8, f'{dot(c8)}.001_vs_DMSO_DG37_A01', '')]}
    # the Compound tab report columns (wt .. shared, next_step, comment): the rows of one batch disagree on purpose
    rc = ('wt', 'ko_1', 'ko_2', 'bind_1', 'bind_2', 'ubi', 'shared', 'next_step', 'comment')
    st = {cuc(c7, 'Pw20VD_WT'): ('YES', 'YES', 'YES', 'In progress', 'NO', 'NO', 'YES', '', ''),
          cuc(c7, 'Pw20VD_KO'): ('YES', 'YES', 'YES', 'NO', 'NO', 'YES', 'NO', 'repeat the KO', ''),
          cuc(c8, 'Pw21VD_WT'): ('YES', 'NO', 'IN PROGRESS', 'NO', 'NO', 'NO', 'NO', '', 'first run'),
          cuc(c8, 'Pw21VD_KO'): ('YES', 'NO', 'IN PROGRESS', 'NO', 'NO', 'NO', 'NO', '', 'second run'),
          cuc(c8, 'Pw22VD_WT', '002'): ('NO',) * 7 + ('', 'negative result'),
          cuc(c8, 'Pw22VD_KO', '002'): ('NO',) * 7 + ('', 'negative result')}
    for (date, fname), exps in folders.items():
        d = os.path.join(vdir, date); os.makedirs(d, exist_ok=True)
        pd.DataFrame([{'id': next(rid), 'uniquecontrast': uc, 'srbnumber': uc.split('_vs_')[0].replace('.', '-'), 'condition': cond,
                       'target': f'{GENES[0]};{GENES[1]}', **dict(zip(rc, st.get(uc, ('NO',) * 7 + ('', ''))))}
                      for c, uc, cond in exps]
                     ).to_csv(os.path.join(d, f'{fname}_REPORT.csv'), index=False)
        rows = []
        for c, uc, cond in exps:
            for g in GENES[:60]:
                lf = 3.0 if (date == '20260625' and uc == cuc(c7, 'Pw20VD_WT')) else float(rng.normal(0, 1.5))
                pv = float(rng.uniform(1e-6, 1))
                if '.002_' in uc and g in GENES[:2]:
                    lf, pv = 0.2, 0.5                      # batch 002: both targets not significant
                rows.append({'id': next(rid), 'pg': PG_OF[g], 'uniquecontrast': uc, 'logfc': lf, 'pvalue': pv,
                             'adjpval': min(pv * 2, 1.0), 'significant': int(pv < 0.05 and abs(lf) > 1), 'genes': g})
        pd.DataFrame(rows).to_csv(os.path.join(d, f'{fname}_MEASURE.csv'), index=False)
    pd.DataFrame({'id': [1, 2], 'target': GENES[:2], 'msscore': [50.0, 20.0], 'associationscore': [0.5, 0.2]}
                 ).to_csv(os.path.join(vdir, '20260625', '202606025_MSSCORE.csv'), index=False)
    cfg_p = os.path.join(out, 'config.yaml')
    cfg = yaml.safe_load(open(cfg_p))
    cfg['VALIDATION_DIR'] = os.path.join(out_rel, 'validation')
    yaml.safe_dump(cfg, open(cfg_p, 'w'), sort_keys=False)
    return cuc(c7, 'Pw20VD_WT')


def main(out_rel='tmp', seed=42):
    out = os.path.join(REPO_ROOT, out_rel)
    os.makedirs(out, exist_ok=True)
    rng = np.random.RandomState(seed)
    make_df_raw_ms(out, rng)
    make_fbx_gene_sar(out, rng)
    make_sources_config(out, out_rel, rng)
    print(f'> synthetic fixture -> {out}/  (config: {out_rel}/config.yaml)')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Generate the synthetic Px test fixture.')
    ap.add_argument('--out', default='tmp', help='output dir, relative to repo root (default: tmp)')
    args = ap.parse_args()
    main(args.out)
