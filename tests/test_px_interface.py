"""Unit tests for python/Px_interface.py, exercised on the synthetic fixture.

The heavy pipeline (DATA load -> combine -> get_iface, and the render) is run ONCE and
cached module-side (see _pipeline); each test only asserts on the cached results, so
assertions can be tweaked without paying the run cost again.

Run from the repo root:
    python -m unittest discover -s tests
or:
    python tests/test_px_interface.py
"""
import os, sys, json, unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # so `import make_synthetic` resolves

import numpy as np
import pandas as pd
import make_synthetic                       # the fixture generator (tests/make_synthetic.py)
import python.Px_interface as px            # module under test (chdir's to repo root on import)

_CFG = 'tmp/config.yaml'
_CACHE = {}


def _pipeline():
    """Generate the synthetic fixture and run DATA + OUTPUT through get_iface once; cache the result.

    Returns (params, data, output) with every DATA/OUTPUT attribute populated. IFACE_OVERWRITE is
    True in the synthetic config, so get_iface builds + saves the render inputs (no frames freed).
    """
    if 'built' not in _CACHE:
        make_synthetic.main('tmp')                       # (re)build the fixture deterministically
        params = px.PARAMS(_CFG).load_params()
        data = px.DATA()
        data.load_chemical_lib_df(params)
        data.load_old_df(params)
        data.load_new_df(params)
        data.get_contaminants_and_controls(params)
        data.get_gene_research(params)
        output = px.OUTPUT()
        output.combine_datasets(data, params)
        output.get_de_validated(data, params)
        output.get_iface(data, params)
        _CACHE['built'] = (params, data, output)
    return _CACHE['built']


def _ubi_fixture(compounds_df):
    """Made-up ubiquitinomics plots on two batches of the panel (fake genes UG_*): batch A has a 30 min and a 15 min
    experiment, with three sites (K1 significant) of each of its first two panel genes; batch B has one Bz experiment.
    Each experiment has 500 UG_* sites, every 25th one significant.
    Returns (ubi_experiments, ubi_sites, (batch A, batch B, the two genes of A))."""
    rng = np.random.default_rng(3)
    g = (compounds_df.dropna(subset=['molecule_batch_id']).groupby('molecule_batch_id')['gene']
         .apply(lambda x: sorted(set(x))[:2]))
    a, b = g.index[:2]
    rep = pd.DataFrame({'id': range(3), 'uniqueubicontrast': ['UA30', 'UA15', 'UB'], 'molecule_batch_id': [a, a, b],
                        'timepoint': ['30min', '15min', '15min']})
    names = pd.Series({'UA30': 'C - DMSO', 'UA15': 'C - DMSO', 'UB': 'C-001_60_Bz - DMSO_60'})
    rows = [[uc, f'UG_{i % 50:02d}', f'UG_{i % 50:02d}_K{i}', rng.normal(0, 0.4), 10 ** rng.uniform(-1.3, 0.2), i % 25 == 0]
            for uc in names.index for i in range(500)]
    rows += [[uc, x, f'{x}_K{k}', 0.8, 0.1, k == 1] for uc in ('UA30', 'UA15') for x in g[a] for k in (1, 2, 3)]
    sites = pd.DataFrame(rows, columns=['uniqueubicontrast', 'genes', 'genes_ptm', 'logfc', 'se_coeff', 'significant'])
    return px.ubi_experiments(rep, names), sites, (a, b, g[a])


class TestDataPipeline(unittest.TestCase):
    """Assertions on the loaded/combined frames from the synthetic fixture."""

    @classmethod
    def setUpClass(cls):
        cls.params, cls.data, cls.output = _pipeline()

    def test_params_load(self):
        """load_params exposes every YAML key as an attribute with the right type."""
        # the paths the pipeline needs are present as attributes
        self.assertTrue(all(hasattr(self.params, k) for k in
                            ['DFRAW_PATH', 'MS_PATH', 'FBX_DIR', 'GENE_SAR_OUT', 'CHEMLIB_PATH']))
        # numeric config keys keep their YAML type (not strings)
        self.assertIsInstance(self.params.PHARMA_R2_CUTOFF, float)

    def test_serac_df(self):
        """load_chemical_lib_df returns compound+smiles and maps yes/no columns to {0,1,NaN}."""
        sdf = self.data.serac_df
        # required columns exist
        self.assertTrue({'compound', 'smiles'}.issubset(sdf.columns))
        # each yes/no column holds only 0/1 (plus NaN), never the raw 'yes'/'no' strings
        for c in ['Px_validated_WT(yes/no)', 'Px_Ligase_dependent(yes/no)', 'Px_repetition(yes/no)']:
            self.assertTrue(set(sdf[c].dropna().unique()).issubset({0, 1}))

    def test_df_raw_and_df_ms(self):
        """load_old_df derives ms_score (-log10(p) * -logfc, not clipped since 2026-10-26) and a per-(gene,plate) df_ms."""
        import numpy as np
        df = self.data.df_raw
        # ms_score and the -log10 helper column are created
        self.assertIn('ms_score', df.columns)
        self.assertIn('-log10(p-value)', df.columns)
        # ms_score is the formula, with no clip
        self.assertTrue(np.allclose(df['ms_score'], -np.log10(df['pvalue']) * -df['logfc']))
        # df_ms is unique per (genes, MSPlate)
        self.assertFalse(self.data.df_ms.duplicated(['genes', 'MSPlate']).any())

    def test_fbx_load(self):
        """load_new_df concats both tranches and builds a uniquecontrast->compound map."""
        # both synthetic tranches were discovered
        self.assertEqual(len(self.data.FBX_TRANCHES), 2)
        # the three FBX tables are non-empty
        self.assertTrue(all(len(t) > 0 for t in
                            [self.data.FBX_MEASURE, self.data.FBX_MSSCORE, self.data.FBX_REPORT]))
        # uc2compound is a Series keyed by uniquecontrast
        self.assertIsInstance(self.data.uc2compound, pd.Series)
        # target2R2_df carries the renamed 'genes' + 'R2' columns
        self.assertTrue({'genes', 'R2'}.issubset(self.data.target2R2_df.columns))

    def test_contaminants_and_controls(self):
        """get_contaminants_and_controls copies CONTROLS and reads the contaminants Molecule Name list."""
        # controls come straight from config
        self.assertEqual(self.data.control_compounds, self.params.CONTROLS)
        # contaminants is a non-empty list of compound names
        self.assertIsInstance(self.data.contaminants, list)
        self.assertTrue(len(self.data.contaminants) > 0)

    def test_gene_research(self):
        """get_gene_research loads a list of per-gene records keyed by gene_name."""
        gr = self.data.gene_research
        # it's a list of dicts, each carrying a gene_name
        self.assertIsInstance(gr, list)
        self.assertIn('gene_name', gr[0])

    def test_combine_measure(self):
        """combine_datasets MEASURE tags each row's source and unions FBX + df_raw-only."""
        m = self.output.measure
        # required columns incl. the source tag
        self.assertTrue({'compound', 'genes', 'plate', 'uniquecontrast', 'source'}.issubset(m.columns))
        # source is only ever FBX or df_raw
        self.assertTrue(set(m['source'].unique()).issubset({'FBX', 'df_raw'}))
        # a tranche-derived date was attached
        self.assertIn('date', m.columns)

    def test_combine_mscore(self):
        """MS-SCORE is one row per (genes, uniquecontrast) — per compound EXPERIMENT, not collapsed
        to the best compound per (genes, plate). A gene-plate may carry several compounds now."""
        ms = self.output.mscore
        # no duplicate (genes, uniquecontrast) keys survive the dedup
        self.assertFalse(ms.duplicated(['genes', 'uniquecontrast']).any())
        # per-compound granularity: at least one (genes, plate) carries more than one compound row
        self.assertGreater(int(ms.groupby(['genes', 'plate']).size().max()), 1)

    def test_combine_report(self):
        """REPORT is one row per uniquecontrast, with a plate date."""
        # uniquecontrast is unique
        self.assertFalse(self.output.report.duplicated('uniquecontrast').any())
        # date column present
        self.assertIn('date', self.output.report.columns)

    def test_plate2date(self):
        """plate2date maps every plate seen in report (no NaT dates in report)."""
        # every report row resolved to a date
        self.assertFalse(self.output.report['date'].isna().any())

    def test_de_validated(self):
        """get_de_validated splits serac_df targets/compounds by ligase dependency."""
        out = self.output
        # all four outputs are lists
        self.assertTrue(all(isinstance(x, list) for x in
                            [out.validated_targets, out.devalidated_targets,
                             out.validated_compounds, out.devalidated_compounds]))
        # validated compounds are exactly the ligase-dependent (==1) ones with a target
        sdf = self.data.serac_df
        expected = set(sdf[(sdf['Px_Ligase_dependent(yes/no)'] == 1)
                           & (sdf['Px_Target_interest'].notnull())]['compound'])
        self.assertEqual(set(out.validated_compounds), expected)

    def test_validated_target_file_override(self):
        """VALIDATED_TARGET_FILE replaces the CDD-derived validated_targets with the file's
        comma/whitespace-delimited gene list (upper-cased, deduped); empty/absent keeps CDD."""
        import tempfile
        from types import SimpleNamespace
        out = px.OUTPUT()
        # a comma + newline + whitespace mix, mixed case -> normalised to a sorted upper-case set
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as f:
            f.write("brd4, myc\nCDK9  tp53,brd4\n")
            path = f.name
        out.get_de_validated(self.data, SimpleNamespace(VALIDATED_TARGET_FILE=path))
        # the override wins: exactly the file's genes, upper-cased and deduped
        self.assertEqual(out.validated_targets, ['BRD4', 'CDK9', 'MYC', 'TP53'])
        # empty/absent -> CDD-derived list is kept (non-empty from the fixture, not the override set)
        out2 = px.OUTPUT()
        out2.get_de_validated(self.data, SimpleNamespace(VALIDATED_TARGET_FILE=''))
        self.assertNotEqual(set(out2.validated_targets), {'BRD4', 'CDK9', 'MYC', 'TP53'})
        os.remove(path)

    def test_iface_df(self):
        """get_iface builds gene dots with R2/association filled to 0.0 (never NaN)."""
        idf = self.output.iface_df
        # the axis + colour columns exist
        self.assertTrue({'gene', 'ms_score', 'R2', 'association_score', 'disease_area'}.issubset(idf.columns))
        # missing R2 / association were filled with 0.0, so no NaN on the axes
        self.assertFalse(idf[['R2', 'association_score']].isna().any().any())

    def test_compounds_df_membership(self):
        """Every compound in compounds_df is present in serac_df (library filter applied)."""
        # no compound leaks into the viz that isn't in the library
        self.assertTrue(set(self.output.compounds_df['compound'])
                        .issubset(set(self.data.serac_df['compound'])))

    def test_compounds_df_ms_score(self):
        """Each compound experiment carries its OWN per-(gene,compound,plate) MS score, for the MS slider (pl[8]).
        Real (non-completion) hit rows always have a score; completion rows are null (a tested-target row gets its
        validation score). Since 2026-10-26 the dot's z follows gene_ms_score and stays fixed, so an experiment may
        score above its gene's z (an FBX score wins over a higher legacy one)."""
        cdf = self.output.compounds_df
        # the per-compound MS column reached compounds_df
        self.assertIn('ms_score', cdf.columns)
        comp = cdf['is_completion'].fillna(False)
        # every real hit row has a numeric MS score
        self.assertEqual(int(cdf.loc[~comp, 'ms_score'].isna().sum()), 0)
        # completion rows that are not tested-target rows carry no score
        self.assertTrue(cdf.loc[comp & ~cdf['is_target'], 'ms_score'].isna().all())
        # each dot names the source of its z
        self.assertTrue(set(self.output.iface_df['ms_source']) <= {'validation', 'FBX', 'April-May', ''})

    def test_validation_stem_completion(self):
        """Stem completion adds ride-along rows for measured-but-not-significant conditions,
        and omits conditions where the compound was never run.

        Fixture: SRB-0000006 on G_00000 is a significant-down hit on Pw10WT/Pw10MLN/Pw11WT,
        measured-but-not-significant on Pw10KO, and never run on Pw11KO. So compounds_df must
        carry Pw10KO as an is_completion row (gene shown in the insignificant zone) and must
        NOT carry any Pw11KO row.
        """
        cdf = self.output.compounds_df
        # the completion flag column exists
        self.assertIn('is_completion', cdf.columns)
        sel = cdf[(cdf['gene'] == 'G_00000') & (cdf['compound'] == 'SRB-0000006')]
        by_plate = sel.set_index('plate')['is_completion'].to_dict()
        # the significant conditions are present and flagged as real hits (not completion)
        for p in ['Pw10WT', 'Pw10MLN', 'Pw11WT']:
            self.assertIn(p, by_plate, f'{p} hit missing')
            self.assertFalse(bool(by_plate[p]), f'{p} should be a real hit, not completion')
        # Pw10KO is added as a completion row (compound run there, gene measured but not significant)
        self.assertTrue(bool(by_plate.get('Pw10KO')), 'Pw10KO completion row missing')
        # Pw11KO is omitted entirely (compound never run on that condition)
        self.assertNotIn('Pw11KO', by_plate, 'Pw11KO should be omitted (compound not run there)')

    def test_primary_screen_attach(self):
        """For a validation hit, the compound's broad primary-screen volcano is attached to the
        stem (flagged is_primary) so the hover-trace can link primary -> WT -> KO.

        Fixture: SRB-0000006 / G_00000 is a strong significant-down hit on the broad plate Pw00
        (non-validation) as well as on the Pw10/Pw11 validation stems. So compounds_df must carry
        exactly one is_primary row for that pair, on Pw00, and it must NOT be a WT/MLN/KO plate."""
        cdf = self.output.compounds_df
        # the primary flag column exists
        self.assertIn('is_primary', cdf.columns)
        sel = cdf[(cdf['gene'] == 'G_00000') & (cdf['compound'] == 'SRB-0000006')]
        prim = sel[sel['is_primary']]
        # exactly one primary volcano is attached, on the broad (non-validation) plate Pw00
        self.assertEqual(len(prim), 1)
        self.assertEqual(prim['plate'].iloc[0], 'Pw00')
        # it is a primary-screen plate, not a WT/MLN/KO validation condition
        self.assertFalse(prim['plate'].iloc[0].endswith(('WT', 'MLN', 'KO')))
        # the primary hit is a real significant row flagged in place (not a "not significant" ride-along)
        self.assertFalse(bool(prim['is_completion'].iloc[0]))
        # the validation-condition rows for the same pair are NOT flagged primary
        self.assertFalse(sel[sel['plate'].isin(['Pw10WT', 'Pw10KO', 'Pw11WT'])]['is_primary'].any())

    def test_iface_files_saved(self):
        """get_iface saves the four render inputs to IFACE_DIR."""
        d = self.params.IFACE_DIR
        # all four checkpoint files were written
        for f in ['iface_df.parquet', 'compounds_df.parquet', 'meas.parquet', 'plate2date.json']:
            self.assertTrue(os.path.exists(os.path.join(d, f)), f'{f} not saved')


class TestValidationOnlyTranche(unittest.TestCase):
    """A validation-only tranche ships MEASURE + REPORT but no MSSCORE (its MS scores were computed
    in an earlier tranche). _fbx_csv returns None for the absent kind, load_new_df skips it instead
    of raising StopIteration, and the whole pipeline still builds — the tranche's plates flow through
    via MEASURE/REPORT and its folder date lands in plate2date."""

    @classmethod
    def setUpClass(cls):
        import glob
        make_synthetic.main('tmp_valonly')
        cls.params = px.PARAMS('tmp_valonly/config.yaml').load_params()
        tranches = sorted(t for t in glob.glob(os.path.join(cls.params.FBX_DIR, '*')) if os.path.isdir(t))
        cls.latest = tranches[-1]
        cls.removed = glob.glob(os.path.join(cls.latest, '*FBX_MSSCORE*.csv'))
        for f in cls.removed:
            os.remove(f)                                  # drop MSSCORE -> simulate a validation-only drop-in
        data = px.DATA()
        data.load_chemical_lib_df(cls.params); data.load_old_df(cls.params)
        data.load_new_df(cls.params)                      # must NOT raise StopIteration
        data.get_contaminants_and_controls(cls.params); data.get_gene_research(cls.params)
        out = px.OUTPUT()
        out.combine_datasets(data, cls.params)
        out.get_de_validated(data, cls.params)
        out.get_iface(data, cls.params)                   # full build must complete
        cls.data, cls.out = data, out

    def test_precondition_msscore_removed(self):
        # the latest tranche really did have an MSSCORE for us to delete
        self.assertTrue(self.removed)

    def test_fbx_csv_none_for_absent_kind(self):
        files = self.data.TRANCHE_CSVS[self.latest]       # the tranche's csv list, as load_new_df saw it
        # absent kind -> None; the kinds the tranche does have still resolve to a path
        self.assertIsNone(px._fbx_csv(files, 'MSSCORE'))
        self.assertIsNotNone(px._fbx_csv(files, 'MEASURE'))
        self.assertIsNotNone(px._fbx_csv(files, 'REPORT'))

    def test_msscore_loaded_from_other_tranches(self):
        # MSSCORE is still populated from the tranche(s) that have it
        self.assertGreater(len(self.data.FBX_MSSCORE), 0)

    def test_latest_tranche_date_in_plate2date(self):
        # the validation-only tranche's plates still carry its folder date (sourced from REPORT)
        _d = os.path.basename(self.latest)[:8]
        self.assertIn(f'{_d[:4]}-{_d[4:6]}-{_d[6:8]}', set(self.out.plate2date.values()))


class TestDuplicateTrancheDate(unittest.TestCase):
    """Duplicate-tranche gotcha: plate2date is built by dict.update over the SORTED tranches, so when
    two date folders hold the SAME plate names the LATER folder wins the date (and the earlier date
    vanishes). Guards the diagnosed Plate 12/14 issue — identical plates copied under a newer date."""

    def test_later_tranche_wins_shared_plate_date(self):
        import glob, shutil
        make_synthetic.main('tmp_dup')
        params = px.PARAMS('tmp_dup/config.yaml').load_params()
        newdate = '20260701'                              # a LATER date carrying the SAME plates
        dst = os.path.join(params.FBX_DIR, newdate)
        if os.path.isdir(dst): shutil.rmtree(dst)         # clear any leftover from a prior run
        tranches = sorted(t for t in glob.glob(os.path.join(params.FBX_DIR, '*')) if os.path.isdir(t))
        src = tranches[-1]; src_name = os.path.basename(src)
        os.makedirs(dst)
        for f in os.listdir(src):
            shutil.copy(os.path.join(src, f), os.path.join(dst, f.replace(src_name, newdate)))
        data = px.DATA()
        data.load_chemical_lib_df(params); data.load_old_df(params); data.load_new_df(params)
        data.get_contaminants_and_controls(params); data.get_gene_research(params)
        out = px.OUTPUT(); out.combine_datasets(data, params)
        shared = pd.read_csv(px._fbx_csv(data.TRANCHE_CSVS[dst], 'REPORT'), usecols=['plate'])['plate'].dropna().astype(str).unique()
        # precondition: the duplicated tranche has plates to test
        self.assertGreater(len(shared), 0)
        _later = f'{newdate[:4]}-{newdate[4:6]}-{newdate[6:8]}'
        for p in shared:
            # every shared plate resolves to the LATER folder's date (last-tranche-wins)
            self.assertEqual(out.plate2date.get(p), _later)


class TestValidationDir(unittest.TestCase):
    """VALIDATION_DIR (2026-10-09): validation exports shaped like the real JSC_Demo folders load as
    tranches. Their folder date goes only to plates with no date yet (re-runs and primary-screen
    references keep their first date); a contrast in several tranches keeps only the newest copy; a
    per-target MSSCORE (no contrast column) is skipped; the full build completes."""

    @classmethod
    def setUpClass(cls):
        make_synthetic.main('tmp_vdir')
        cls.reexported = make_synthetic.add_validation_dir('tmp_vdir')
        params = px.PARAMS('tmp_vdir/config.yaml').load_params()
        data = px.DATA()
        data.load_chemical_lib_df(params); data.load_old_df(params)
        data.load_new_df(params)
        data.get_contaminants_and_controls(params); data.get_gene_research(params)
        out = px.OUTPUT()
        out.combine_datasets(data, params)
        out.get_de_validated(data, params)
        out.get_iface(data, params)                       # full build must complete
        out.build_interface(data, params, 'tmp_vdir/out_test')   # and the render (a no-plate row crashed it)
        cls.data, cls.out = data, out

    def test_volcano_colours_targets_only(self):
        """Input: validation exports whose report names the targets G_00000;G_00001. Expected: on a contrast with
        targets, volcano_sig = 1 only for a target with adjpval < 0.05 (any logfc); on the other contrasts it equals
        `significant`; `significant` does not change. Rationale: user decision 2026-10-23 (the reference validation
        volcano colours only the tested targets); the panel hits keep the platform flag."""
        import numpy as np
        m, rep = self.out.meas, self.out.report
        tg = rep.dropna(subset=['target']).drop_duplicates('uniquecontrast')
        pairs = {(u, g.strip()) for u, t in zip(tg['uniquecontrast'].astype(str), tg['target'].astype(str)) for g in t.split(';')}
        val = m['uniquecontrast'].isin(set(tg['uniquecontrast']))
        q = self.out.measure.loc[m.index, 'adjpval'].to_numpy(dtype=float)
        want = np.array([(u, g) in pairs for u, g in zip(m['uniquecontrast'].astype(str), m['genes'].astype(str))]) & (q < 0.05)
        # the fixture holds validation contrasts with targets, and significant non-targets that lose the colour
        self.assertTrue(val.any() and (m.loc[val, 'significant'].fillna(0) > m.loc[val, 'volcano_sig']).any())
        # on a contrast with targets: only the targets with adjpval < 0.05
        self.assertTrue((m.loc[val, 'volcano_sig'].to_numpy() == want[val.to_numpy()]).all())
        # on the other contrasts: the significant flag
        self.assertTrue((m.loc[~val, 'volcano_sig'].to_numpy() == m.loc[~val, 'significant'].fillna(0).to_numpy()).all())
        # the flag itself is the measure flag (the panel hits do not change)
        self.assertTrue((m['significant'].to_numpy() == self.out.measure.loc[m.index, 'significant'].to_numpy()).all())

    def test_validation_volcano_svg_colours_targets_only(self):
        """Input: the rendered fixture build. Expected: each validation volcano SVG (found by its data-keyed name)
        has coloured points (<title> tooltips) only on report targets; a primary volcano can colour other genes.
        Rationale: checks that build_interface passes volcano_sig to the renderer (user decision 2026-10-23)."""
        import re
        from python import functions as fn
        m, rep, vdir = self.out.meas, self.out.report, 'tmp_vdir/out_test/interfaces/volcanoes_px'
        tg = rep.dropna(subset=['target']).drop_duplicates('uniquecontrast')
        targets = {u: {g.strip() for g in t.split(';')} for u, t in zip(tg['uniquecontrast'].astype(str), tg['target'].astype(str))}
        vks = sorted(json.load(open(os.path.join(vdir, 'positions.json'))))
        vsrc = m.rename(columns={'uniquecontrast': 'compound'})
        ymax = fn._stem_shared_ymax(self.out.compounds_df, vsrc, ['WT', 'MLN', 'KO', 'BIND'])
        vh = fn._volcano_data_hash(vsrc, vks, sig_col='volcano_sig')
        sig_other = set(m.loc[(m['significant'] > 0) & ~m['genes'].astype(str).isin({'G_00000', 'G_00001'}),
                              'uniquecontrast'].astype(str))
        checked = 0
        for vk in (v for v in vks if v in targets and v in vh):
            path = os.path.join(vdir, fn._volcano_base_cache_fname(vk, (-8, 8), 350, '.svg', ymax=ymax.get(vk), data=vh[vk]))
            titles = set(re.findall(r'<title>([^<]+)</title>', open(path).read()))
            # the coloured points of a validation volcano are targets only
            self.assertTrue(titles <= targets[vk], vk)
            checked += vk in sig_other
        # some checked volcanoes hold significant non-targets (the old colour rule would show them)
        self.assertGreater(checked, 0)

    def test_render_completes(self):
        """The interface HTML is written for the fixture with validation folders."""
        # build_interface reached the end and wrote the page
        self.assertTrue(os.path.exists('tmp_vdir/out_test/interfaces/Serac_Px_interface.html'))

    def test_contrast_without_plate_dropped(self):
        """A contrast with no plate in the file or in its name is dropped at load (it cannot show)."""
        for t in (self.data.FBX_MEASURE, self.data.FBX_REPORT):
            # no row of the vs_DMSO contrast remains, and no row has a missing plate
            self.assertFalse(t['uniquecontrast'].str.contains('_vs_DMSO_DG37_A01').any())
            self.assertFalse(t['plate'].isna().any())

    def test_validation_tranches_found(self):
        """Both validation folders join the 2 FBX tranches; files without the FBX_ prefix resolve."""
        # 2 validation folders, 4 tranches in all
        self.assertEqual(len(self.data.VAL_TRANCHES), 2)
        self.assertEqual(len(self.data.FBX_TRANCHES), 4)
        # REPORT and MEASURE resolve in each validation folder (names like 202606025_REPORT.csv)
        self.assertTrue(all(px._fbx_csv(self.data.TRANCHE_CSVS[t], k) for t in self.data.VAL_TRANCHES for k in ('REPORT', 'MEASURE')))

    def test_new_plates_get_folder_date(self):
        """A plate first seen in a validation folder takes that folder's date."""
        p2d = self.out.plate2date
        # Pw20VD is new in the 0620 folder, Pw21VD in the 0625 folder
        self.assertEqual(p2d['Pw20VDKO'], '2026-06-20')
        self.assertEqual(p2d['Pw21VDWT'], '2026-06-25')

    def test_existing_plates_keep_first_date(self):
        """A re-run keeps its first validation date; a primary reference keeps its FBX date; a contrast
        with no plate in its name adds no plate."""
        p2d = self.out.plate2date
        # Pw20VDWT is in both folders: the earlier (first) date stays
        self.assertEqual(p2d['Pw20VDWT'], '2026-06-20')
        # Pw00 is the primary-screen reference: the 20260601 FBX tranche date stays
        self.assertEqual(p2d['Pw00'], '2026-06-01')
        # the vs_DMSO contrast has no plate in its name -> no 'nan' plate
        self.assertNotIn('nan', p2d)

    def test_newest_copy_wins(self):
        """The contrast re-exported by the later folder keeps only the later copy (logfc 3.0)."""
        rows = self.data.FBX_MEASURE[self.data.FBX_MEASURE['uniquecontrast'] == self.reexported]
        # the later folder's 60 gene rows only, not 60 + 60
        self.assertEqual(len(rows), 60)
        # with the later folder's values
        self.assertTrue((rows['logfc'] == 3.0).all())
        # one REPORT row for the contrast
        self.assertEqual(int((self.data.FBX_REPORT['uniquecontrast'] == self.reexported).sum()), 1)

    def test_validation_ms_score(self):
        """Input: the per-target MSSCORE of the validation folder (G_00000 50, G_00001 20). Expected: VAL_MSSCORE holds
        both, the two genes sit at those scores with the source 'validation', and the hover names it. Rationale: user
        decision 2026-10-26: a validation target sits at its validation score."""
        # the per-target file reached VAL_MSSCORE and VAL_ASSOC
        self.assertEqual(self.data.VAL_MSSCORE.to_dict(), {'G_00000': 50.0, 'G_00001': 20.0})
        self.assertEqual(self.data.VAL_ASSOC.to_dict(), {'G_00000': 0.5, 'G_00001': 0.2})
        z = self.out.iface_df.set_index('gene').loc[['G_00000', 'G_00001']]
        # the two targets sit at their validation score
        self.assertEqual(z['ms_score'].tolist(), [50.0, 20.0])
        self.assertEqual(set(z['ms_source']), {'validation'})
        # the hover names the source
        page = ''.join(open(f'tmp_vdir/out_test/interfaces/{f}').read()
                       for f in ('Serac_Px_interface.html', 'Serac_Px_interface_data.js'))
        self.assertIn('MS score=50.000 (validation)', page)

    def test_validation_ms_score_on_target_experiments(self):
        """Input: validation contrasts whose REPORT names G_00000;G_00001 (validation scores 50 and 20), on validation
        plates and on the primary reference plate Pw00. Expected: every hit or tested-target row of a named gene on
        such a contrast on a validation plate carries the gene's validation score; the stem completions stay null;
        a row on a primary plate keeps its own score. Rationale: the MS slider filters each experiment; a target's
        validation experiments use its validation score, the primary screen plates the primary score (2026-10-26)."""
        cdf, rep = self.out.compounds_df, self.out.report
        tg = rep.dropna(subset=['target']).drop_duplicates('uniquecontrast')
        pairs = {(g.strip(), u) for u, t in zip(tg['uniquecontrast'].astype(str), tg['target'].astype(str)) for g in t.split(';')}
        own = (pd.Series([(g, u) in pairs for g, u in zip(cdf['gene'].astype(str), cdf['uniquecontrast'].astype(str))], index=cdf.index)
               & cdf['plate'].astype(str).str.contains('(?:WT|MLN|KO|BIND)$', regex=True))
        rows = cdf[own & (~cdf['is_completion'] | cdf['is_target'])]
        # the fixture has such rows for both genes
        self.assertEqual(set(rows['gene']), {'G_00000', 'G_00001'})
        # each carries its gene's validation score
        self.assertTrue((rows['ms_score'] == rows['gene'].map({'G_00000': 50.0, 'G_00001': 20.0})).all())
        # stem completions (not tested-target rows) carry no score
        self.assertTrue(cdf.loc[own & cdf['is_completion'] & ~cdf['is_target'], 'ms_score'].isna().all())
        # rows on contrasts with no report target keep their own score (not 50 or 20 by this rule)
        other = cdf[~own & ~cdf['is_completion'] & cdf['gene'].isin(['G_00000', 'G_00001'])]
        self.assertGreater(len(other), 0)
        self.assertTrue(other['ms_score'].notna().all())
        # a tested-target row on the primary reference plate Pw00 does not take the validation score
        ref = cdf[cdf['is_target'] & ~cdf['plate'].astype(str).str.contains('(?:WT|MLN|KO|BIND)$', regex=True)
                  & cdf['gene'].isin(['G_00000', 'G_00001'])]
        self.assertGreater(len(ref), 0)
        self.assertFalse((ref['ms_score'] == ref['gene'].map({'G_00000': 50.0, 'G_00001': 20.0})).any())

    def test_per_target_msscore_skipped(self):
        """The per-target MSSCORE (target/msscore, no contrast) does not reach FBX_MSSCORE."""
        # no column of the per-target file leaks in
        self.assertNotIn('msscore', self.data.FBX_MSSCORE.columns)
        # every MSSCORE row still has a contrast
        self.assertFalse(self.data.FBX_MSSCORE['uniquecontrast'].isna().any())

    def test_every_tested_target_in_panel(self):
        """Every (target gene, contrast) of the validation REPORTs, with the gene measured, has a panel row
        (a hit, a stem completion or a target row). Before 2026-10-12 a gene that was not significant in
        any condition of a stem had none, so its negative result did not show."""
        rep = self.data.FBX_REPORT.dropna(subset=['target'])
        pairs = {(g, u) for u, t in zip(rep['uniquecontrast'], rep['target']) for g in t.split(';')}
        measured = set(zip(self.data.FBX_MEASURE['genes'], self.data.FBX_MEASURE['uniquecontrast']))
        cdf = self.out.compounds_df
        # all tested and measured pairs are in the panel data
        self.assertLessEqual(pairs & measured, set(zip(cdf['gene'], cdf['uniquecontrast'])))

    def test_negative_target_rows_flagged(self):
        """Batch 002 (plate Pw22VD) has both target genes not significant -> 4 target rows (2 genes x WT/KO)
        with is_target and is_completion set (not a hit: no export, no dot size). Since 2026-10-26 they carry the
        gene's validation score (50 / 20), so the MS slider filters them like the target's other validation rows."""
        cdf = self.out.compounds_df
        r = cdf[cdf['uniquecontrast'].astype(str).str.contains('.002_', regex=False)
                & cdf['gene'].isin(make_synthetic.GENES[:2])]
        # both genes of the ';' target, in both conditions
        self.assertEqual(sorted(zip(r['gene'], r['plate'].astype(str))),
                         sorted((g, p) for g in make_synthetic.GENES[:2] for p in ('Pw22VDKO', 'Pw22VDWT')))
        # tested-target context rows, not hits
        self.assertTrue(r['is_target'].all() and r['is_completion'].all())
        # the gene's validation score
        self.assertEqual(r['ms_score'].tolist(), r['gene'].map(dict(zip(make_synthetic.GENES[:2], [50.0, 20.0]))).tolist())

    def test_both_batches_in_panel(self):
        """Compound 8 has batch 001 (plate Pw21VD) and batch 002 (plate Pw22VD). The target gene's panel
        holds both, each with its own molecule_batch_id; the page flags the 002 rows as target rows."""
        import re
        c8, g0 = make_synthetic.COMPOUNDS[8], make_synthetic.GENES[0]
        cdf = self.out.compounds_df
        r = cdf[(cdf['gene'] == g0) & (cdf['compound'] == c8) & cdf['plate'].astype(str).str.startswith(('Pw21VD', 'Pw22VD'))]
        # one batch id per stem, both present
        self.assertEqual(sorted(set(r['molecule_batch_id'])), [f'{c8}-001', f'{c8}-002'])
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface_data.js') as f:
            v = re.search(r'window\.__GENE_COMPOUNDS__ = (.*?);\n', f.read()).group(1)
        rows = [pl for e in json.loads(json.loads(v[len('JSON.parse('):-1]))[g0][1:] if e[0] == c8 for pl in e[3]]
        # the batch-002 plate rows carry the target flag (pl[11]) to the page
        self.assertLessEqual({'Pw22VDKO', 'Pw22VDWT'}, {pl[0] for pl in rows if pl[11] == 1})

    def test_target_rows_open_stem_js(self):
        """Client side: a target row (pl[11]) on a ticked plate, with its validation score in the MS window, opens
        its stem like a hit, and it keeps its gene in the 3D view; other completion rows still need a real hit."""
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface.html') as f:
            html = f.read()
        # the stem rule
        self.assertIn('if (pl[11] && ticked[pl[0]] && msOk(pl)) okStems[valStemOf(pl[0])] = 1;', html)
        # the gene-visibility rule
        self.assertIn('if (pl[6] && !pl[11]) continue;', html)

    def test_compound_table(self):
        """Compound tab (2026-11-12). Input: validation exports whose reports name G_00000;G_00001, for compound 7
        (batch 001) and compound 8 (batch 001 on Pw21VD, batch 002 on Pw22VD). Expected: one row per (Molecule-Batch
        ID, target gene): 3 batches x 2 genes. Rationale: the tab lists the tested targets, one row per batch."""
        c7, c8 = make_synthetic.COMPOUNDS[7], make_synthetic.COMPOUNDS[8]
        want = [(f'{c}-{b}', g, c) for c, b in ((c7, '001'), (c8, '001'), (c8, '002')) for g in make_synthetic.GENES[:2]]
        ct = self.out.compound_table
        # the rows, in Molecule-Batch ID then gene order
        self.assertEqual([tuple(r) for r in ct[['molecule_batch_id', 'gene', 'compound']].itertuples(index=False)], want)
        # the report codes of each batch (2026-12-01): YES wins over the other rows, then IN PROGRESS, then NO
        codes = {b: ''.join(r) for b, r in zip(ct['molecule_batch_id'], ct[list(px.fn.REPORT_STATUS_COLUMNS)].values.tolist())}
        self.assertEqual(codes, {f'{c7}-001': 'YYYPNYY', f'{c8}-001': 'YNPNNNN', f'{c8}-002': 'NNNNNNN'})
        # the texts of a batch: the different texts of its rows
        txt = ct.drop_duplicates('molecule_batch_id').set_index('molecule_batch_id')
        self.assertEqual(txt.loc[f'{c7}-001', 'next_step'], 'repeat the KO')
        self.assertEqual(set(txt.loc[f'{c8}-001', 'comment'].split(' | ')), {'first run', 'second run'})
        self.assertEqual(txt.loc[f'{c8}-002', 'comment'], 'negative result')

    def test_compound_table_checkpoint(self):
        """Input: a second get_iface with IFACE_OVERWRITE=False. Expected: it loads compound_table.parquet and
        silent_df.parquet, equal to the built frames. Rationale: a build from the checkpoint must keep the Compound
        tab, its "-" rows included."""
        params = px.PARAMS('tmp_vdir/config.yaml').load_params()
        params.IFACE_OVERWRITE = False
        out = px.OUTPUT()
        out.get_iface(px.DATA(), params)
        # the loaded table is the built one
        pd.testing.assert_frame_equal(out.compound_table, self.out.compound_table)
        # the loaded experiments of the batches with no hit are the built ones
        pd.testing.assert_frame_equal(out.silent_df, self.out.silent_df)

    def test_silent_batches(self):
        """Input: the fixture, whose last compound has no significant gene on any plate. Expected: silent_df holds only
        that batch, with one row per plate, its gene count and its structure. Rationale: every other batch has a hit,
        and the controls and contaminants stay out (user request 2026-12-09)."""
        sd, c = self.out.silent_df, make_synthetic.COMPOUNDS[-1]
        # only the batch of the silent compound
        self.assertEqual(set(sd['molecule_batch_id']), {f'{c}-001'})
        # one experiment per plate of the fixture
        self.assertEqual(sorted(sd['plate']), sorted(make_synthetic.PLATES))
        # each experiment has its gene count and the structure of its compound
        self.assertTrue(sd['n_genes'].gt(0).all() and sd['smiles'].notna().all())

    def test_compound_table_page(self):
        """Input: the rendered fixture. Expected: data.js holds __COMPOUND_TABLE__ (the config default columns, the 6
        tested-target rows, the page size of the fixture config); the page holds the two tabs, the Plates and
        Activity boxes, the table, the structure popup, and the rules that build and filter the rows. Rationale: the
        page builds the significant rows and the status columns from the panel rows, so a ticked status always has
        its volcano in the open row."""
        import re
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface_data.js') as f:
            js = f.read()
        m = re.search(r'window\.__COMPOUND_TABLE__ = JSON\.parse\((".*?")\);', js)
        ct = json.loads(json.loads(m.group(1)))
        # the no-level box starts ticked when the config has no ACTIVITY_NO_LEVEL
        self.assertIn('window.__ACTIVITY_NO_LEVEL__ = true;\n', js)
        # the status columns (2026-12-07, no MLN): Primary from the plates, the others from the validation report
        self.assertEqual(ct['cols'], ['Primary', 'WT', 'KO_1', 'KO_2', 'BIND_1', 'BIND_2', 'UBI', 'SHARED'])
        # the place of each column in the report codes; -1: from the plates
        self.assertEqual(ct['rep'], [-1, 0, 1, 2, 3, 4, 5, 6])
        # the tested-target rows: the batch, gene and compound, the report codes in column order, the next step, the comment
        t = self.out.compound_table.fillna('')
        st = ['wt', 'ko_1', 'ko_2', 'bind_1', 'bind_2', 'ubi', 'shared']
        self.assertEqual(ct['rows'], [[r.molecule_batch_id, r.gene, r.compound, ''.join(getattr(r, c) or '-' for c in st),
                                       r.next_step, r.comment] for r in t.itertuples(index=False)])
        # the rows per page come from config COMPOUND_TABLE_PAGE_SIZE (50 in the fixture, 100 by default)
        self.assertEqual(ct['page'], 50)
        # the "-" rows (user request 2026-12-09): __SILENT__ holds one entry per batch with no hit, apart from the panels
        grab = lambda n: json.loads(json.loads(re.search(r'window\.__' + n + r'__ = JSON\.parse\((".*?")\);', js, re.S).group(1)))
        sil, c = grab('SILENT'), make_synthetic.COMPOUNDS[-1]
        self.assertEqual([e[0] for e in sil], ['__META__', c])
        self.assertNotIn('-', grab('GENE_COMPOUNDS'))
        # the structure image of the compound
        self.assertEqual(sil[1][1], c)
        # a plate row per experiment: no logfc, its own volcano, the Silent level, the batch id, a row hit (pl[6] = 0)
        rows = sil[1][3]
        self.assertEqual(sorted(pl[0] for pl in rows), sorted(make_synthetic.PLATES))
        self.assertTrue(all(pl[1] == '' and pl[2].endswith('.svg') and pl[3] == 'Silent' and pl[5] == f'{c}-001'
                            and pl[6] == 0 and pl[9] is None for pl in rows))
        # the volcano files exist, and the volcano gene search has them
        vdir = 'tmp_vdir/out_test/interfaces/volcanoes_px'
        with open(os.path.join(vdir, 'image_vk.json')) as f:
            ivk = json.load(f)
        self.assertTrue(all(os.path.exists(os.path.join(vdir, pl[2])) and pl[2] in ivk for pl in rows))
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface.html') as f:
            html = f.read()
        # the two tabs, the boxes of the filter area and the table
        self.assertIn('<div class="tab on" data-tab="explorer">Explorer</div>', html)
        self.assertIn('data-tab="compound"', html)
        self.assertIn('<input type="checkbox" id="cmp-prim" checked>primary', html)
        self.assertIn('<input type="checkbox" id="cmp-val" checked>validation', html)
        self.assertIn('<input type="checkbox" id="cmp-dv" checked>devalidated', html)
        self.assertIn('<span id="cmp-acts"></span>', html)
        self.assertIn('<table id="cmp-table">', html)
        # the structure popup of the Molecule-Batch ID cell
        self.assertIn('<div id="cmp-img"></div>', html)
        self.assertIn('<td class="cmp-mb">', html)
        # one row per batch (the compound id without one); a row needs a hit (not a completion row)
        self.assertIn('var k = pl[5] || t[0], b = by[k] || (by[k] = {st: 0, aP: 0, aV: 0, hit: 0})', html)
        self.assertIn('if (!b.hit) return;', html)
        # a hit counts for its plate kind; a tested-target experiment counts for validation
        self.assertIn('if (!pl[6]) { b.hit = 1; if (v) b.aV |= ctLevelBit(pl[3]); else b.aP |= ctLevelBit(pl[3]); }', html)
        self.assertIn('else if (pl[11] && v) b.aV |= ctLevelBit(pl[3]);', html)
        # Primary = a primary-screen plate (any batch); a suffix = a validation plate of the same batch
        self.assertIn('if (!v) { if (prim >= 0) pbit = 1 << prim; }', html)
        self.assertIn('else if (sx in suf) b.st |= 1 << suf[sx];', html)
        # a row passes when a ticked plate kind has a hit with a ticked activity level, the devalidated
        # box is ticked or its compound is not in the devalidated list, and the Targets toggle is off or its gene is hot
        self.assertIn('if ((wPl ? ctPlateHit(r, mP, mv, ticked) : (r.aP & mP) || (r.aV & mv)) && (wD || !r.dv) && (!ctHotOn || r.hot)) out.push(r);', html)
        # the validation box counts only a row with a tick in a status column other than Primary (user request 2026-12-09)
        self.assertIn('r.vt = CT.cols.some(function(c, j) { return j !== prim && ctRank(r, j) === 0; }) ? 1 : 0;', html)
        # a "-" row passes the validation box with a validation-plate experiment (it has no report)
        self.assertIn('var mv = r.vt || r.gene === "-" ? mV : 0;', html)
        # the "-" rows come from __SILENT__ through the same row build; "-" sorts last in the gene column
        self.assertIn('var GC = Object.assign({"-": window.__SILENT__ || []}, GENE_COMPOUNDS);', html)
        self.assertIn('(r[k] === "" || r[k] === "-" ? ', html)
        self.assertIn('r.pv = !!(cs.pl && ctPlateHit(r, mP, mv, cs.pl));', html)
        self.assertIn('r.dv = cmpDevalidatedSet[r.cmp] ? 1 : 0;', html)
        # the Activity and devalidated boxes start as in the Explorer
        self.assertIn('ctLevels.forEach(function(a) { ctTicked[a] = !def || def.indexOf(a) >= 0; });', html)
        self.assertIn('cmpDv.checked = !cmpValDefaults || cmpValDefaults.indexOf(cmpValLabelNo) >= 0;', html)
        # the no-level box (key ""): its start state from the config, its label, and "all" / "none" set it too
        self.assertIn('ctTicked[""] = window.__ACTIVITY_NO_LEVEL__ !== false;', html)
        self.assertIn("(a ? rbEsc(a) : 'no level')", html)
        self.assertIn('Object.keys(ctTicked).forEach(function(l) { ctTicked[l] = a === "all"; });', html)
        # a hit with no level passes only when the no-level box is ticked (user request 2026-12-09)
        self.assertIn('Object.keys(ctTicked).forEach(function(a) { if (ctTicked[a]) tick |= ctLevelBit(a); });', html)
        self.assertNotIn('tick = CT_NOLVL', html)
        # an open row shows the plate rows of the ticked kinds, the primary rows also under "validation" (user request
        # 2026-12-09), and only the Explorer plates when that box is ticked
        self.assertIn('return (isValidationPlate(pl[0]) ? wV : wP || wV) && (!wPl || ticked[pl[0]]);', html)
        self.assertIn('volcanoHtml(r.t, vps, r.gene, r.cmp)', html)
        # a report column is not a plate suffix; its cell shows the row's code: tick, cross, yellow hourglass, or empty
        self.assertIn('else if (CT.rep[j] < 0) suf[C] = j;', html)
        self.assertIn("P: CT_WAIT}[r.rv.charAt(CT.rep[j])] || '';", html)
        self.assertIn('fill="#f6c343"', html)
        # a status sort groups ticks, hourglasses, crosses, empty cells; Next step and Comment sort as text, empty last
        self.assertIn('var x = {Y: 0, P: 1, N: 2}[r.rv.charAt(CT.rep[j])];', html)
        self.assertIn('txt = ["mbid", "gene", "nx", "cm"].indexOf(k) >= 0', html)
        self.assertIn('<th data-k="nx">Next step</th><th data-k="cm">Comment</th>', html)

    def test_compound_explorer_plates(self):
        """Input: the rendered fixture. Expected: the Plates section of the Compound tab holds an unticked "Explorer
        plates" box with the count of the Explorer plates; when it is ticked, a row needs a hit of its own batch (or a
        tested-target experiment) on a ticked Explorer plate, of a ticked kind and level, and an open row shows only
        the volcanoes of these plates; a box change or a new plate choice renders the table again. Rationale: user
        request 2026-12-03, show the compounds of chosen plates (e.g. a new primary screen) in the Compound tab."""
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface.html') as f:
            html = f.read()
        # the box starts unticked, so the tab shows all plates as before; the label holds the plate count
        self.assertIn('<input type="checkbox" id="cmp-pl">Explorer plates<span id="cmp-pln"></span>', html)
        self.assertIn('cmpPlN.textContent = " (" + on.length + ")";', html)
        # a plate of the row's batch in the set (the box gives the plates that the Explorer Plates filter ticks)
        self.assertIn('if (!set[pl[0]] || (pl[5] || r.t[0]) !== r.mbid) continue;', html)
        # a hit, or a tested-target experiment on a validation plate, of a ticked kind and level
        self.assertIn('if ((!pl[6] || (pl[11] && v)) && (ctLevelBit(pl[3]) & (v ? mV : mP))) return true;', html)
        # the box renders the table again
        self.assertIn('[cmpPrim, cmpVal, cmpDv, cmpPl].forEach(function(b) { b.addEventListener("change", function() { ctRender(); }); });', html)
        # the tab renders again when the box or its Explorer plates changed since the last render
        self.assertIn('else if (ctPlateKey() !== ctPlKey) ctRender();', html)
        self.assertIn('return cmpPl.checked ? on.join("|") : "";', html)

    def test_compound_search_chips(self):
        """Input: the rendered fixture. Expected: the Compound tab search has a suggestion list and a chip line; the
        names to pin are the genes, batches and compounds of the table, the plates and the plate dates (a date also as
        YYYYMMDD); a row shows when it matches any chip, and a date chip gives the plates of its date block; an open row
        that matched through a pinned plate shows only those plates; a pasted list pins every exact name; a compound
        opened from Explorer clears the chips. Rationale: user request and decisions 2026-12-04 (any chip, pin only,
        a date = its plates)."""
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface.html') as f:
            html = f.read()
        # the search, its suggestion list and the chip line
        self.assertIn('<span id="cmp-sw"><input type="search" id="cmp-search"', html)
        self.assertIn('<div id="cmp-ac"></div></span>', html)
        self.assertIn('<div id="cmp-chips"></div>', html)
        # the names to pin: genes and batches, compounds that are not a batch, plates, the dates of the dated plates
        self.assertIn('ctRows.forEach(function(r) { add("gene", r.gene); add("mb", r.mbid); });', html)
        self.assertIn('ctRows.forEach(function(r) { if (!seen["mb:" + r.cmp]) add("cmp", r.cmp); });', html)
        self.assertIn('Object.keys(D).forEach(function(p) { if (!isValidationPlate(p)) add("date", D[p]); });', html)
        # a date matches also without its dashes
        self.assertIn('return x.t === "date" ? [x.u.replace(/-/g, ""), q.replace(/-/g, "")] : [x.u, q];', html)
        # a row shows when it matches any chip: a hit of its batch on a pinned plate, or its gene, batch or compound
        self.assertIn('r.pv = !!(cs.pl && ctPlateHit(r, mP, mv, cs.pl));', html)
        self.assertIn('if (cs.n && !(r.pv || cs.gene[r.gene] || cs.mb[r.mbid] || cs.cmp[r.cmp])) continue;', html)
        # a date chip gives the plates of its date block
        self.assertIn('return Object.keys(ticked).filter(function(p) { return D[p] === d && !isValidationPlate(p); });', html)
        # an open row that matched through a pinned plate shows only those plates; a row of a gene chip keeps all
        self.assertIn('var vpin = r.pv ? vps.filter(function(pl) { return ctPinPl[pl[0]]; }) : [];', html)
        self.assertIn('if (vpin.length) vps = vpin;', html)
        # a pasted list splits at any character that is not in a name (single backslashes in the page)
        self.assertIn(r"t.split(/[^\w.\-]+/).filter(Boolean).forEach(function(q) {", html)
        # a compound opened from Explorer sets the search text and clears the chips
        self.assertIn('cmpSearch.value = t[0] + " " + currentGene; ctOpen = {}; ctChips = []; ctChipsDraw();', html)

    def test_hot_targets(self):
        """Input: the fixture HOT_TARGETS CSV (G_00000, G_00020, G_00021, g_00030 in lower case, and G_99999 outside the
        panel). Expected: data.js holds __HOT_TARGETS__ = the four genes of the page, in the page spelling; the filter
        line holds the dividers and the Targets toggle, which starts on "all"; each row carries a hot flag. Rationale:
        user request 2026-11-12, the toggle shows only the rows of the hot targets."""
        import re
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface_data.js') as f:
            m = re.search(r'window\.__HOT_TARGETS__ = JSON\.parse\((".*?")\);', f.read())
        # the genes of the page only, matched in any case, sorted
        self.assertEqual(json.loads(json.loads(m.group(1))), ['G_00000', 'G_00020', 'G_00021', 'G_00030'])
        with open('tmp_vdir/out_test/interfaces/Serac_Px_interface.html') as f:
            html = f.read()
        # a divider before a section; the divider of a hidden section hides with it
        self.assertIn('<span class="disp-sep cmp-dv">|</span>', html)
        self.assertIn('<span class="disp-sep cmp-hot">|</span>', html)
        # the toggle starts on "all"
        self.assertIn('<span class="seg active" data-hot="0">all</span><span class="seg" data-hot="1">&#x1F525;</span>', html)
        # the hot flag of a row
        self.assertIn('r.hot = ctHotSet[r.gene] ? 1 : 0;', html)
        # no hot target in the page: no toggle
        self.assertIn('document.querySelectorAll("#cmp-view .cmp-hot")', html)


class TestTestedTargetPairs(unittest.TestCase):
    """tested_target_pairs (2026-11-12): the Compound tab rows, one per (Molecule-Batch ID, gene) that a
    validation report names as a target."""

    def test_pairs(self):
        """Input: u1 names 'G1; G2' (split + strip) for batch C1-001, u2 names G1 for batch C1-002, u3 names no
        target, u4 has no batch id, u5 repeats G1 for C1-001. Expected: (C1-001, G1), (C1-001, G2), (C1-002, G1)."""
        rep = pd.DataFrame({'uniquecontrast': ['u1', 'u2', 'u3', 'u4', 'u5'], 'compound': ['C1', 'C1', 'C2', 'C3', 'C1'],
                            'target': ['G1; G2', 'G1', None, 'G3', 'G1 ']})
        mbid = pd.Series({'u1': 'C1-001', 'u2': 'C1-002', 'u3': 'C2-001', 'u5': 'C1-001'})
        out = px.tested_target_pairs(rep, mbid)
        # one row per batch and gene, sorted; no row without a target or without a batch id
        self.assertEqual([tuple(r) for r in out.itertuples(index=False)],
                         [('C1-001', 'G1', 'C1'), ('C1-001', 'G2', 'C1'), ('C1-002', 'G1', 'C1')])

    def test_report_columns(self):
        """Input: two report rows of batch C1-001 (target 'G1') and one of C1-002, with ubi YES / NO, bind_1 'in-progress'
        / NO, shared NO / an unknown value, two different comments and one repeated next step (user decision 2026-12-01).
        Expected: one code per status: Y when a row says YES, else P for IN PROGRESS (any case, any separator), else N,
        else ''; the texts join the different texts in row order."""
        rep = pd.DataFrame({'uniquecontrast': ['u1', 'u2', 'u3'], 'compound': ['C1'] * 3, 'target': ['G1', 'G1', 'G1'],
                            'ubi': ['YES', 'NO', 'NO'], 'bind_1': ['in-progress', 'NO', None], 'shared': ['NO', 'n/a', 'maybe'],
                            'next_step': ['repeat', 'repeat ', None], 'comment': ['first', 'second', '']})
        out = px.tested_target_pairs(rep, pd.Series({'u1': 'C1-001', 'u2': 'C1-001', 'u3': 'C1-002'})).set_index('molecule_batch_id')
        # YES wins; IN PROGRESS wins over NO; NO; an empty or unknown value gives ''
        self.assertEqual(out.loc['C1-001', ['ubi', 'bind_1', 'shared']].tolist(), ['Y', 'P', 'N'])
        self.assertEqual(out.loc['C1-002', ['ubi', 'bind_1', 'shared']].tolist(), ['N', '', ''])
        # the different texts, stripped, in row order
        self.assertEqual(out.loc['C1-001', ['next_step', 'comment']].tolist(), ['repeat', 'first | second'])
        self.assertEqual(out.loc['C1-002', ['next_step', 'comment']].tolist(), ['', ''])
        # only the report columns that the input has
        self.assertEqual(out.columns.tolist(), ['gene', 'compound', 'bind_1', 'ubi', 'shared', 'next_step', 'comment'])


class TestSilentExperiments(unittest.TestCase):
    """silent_experiments (user request 2026-12-09): the experiments of the batches with no hit, which the Compound
    tab shows as "-" rows."""

    def test_rules(self):
        """Input: a REPORT of 11 experiments. A: 2 experiments, no hit. B: a hit on 1 of its 2 experiments. C: a hit
        only where the REPORT says Silent. D: a tested target. E: a control. F: not in the library. G: not measured.
        H: no df_raw id (the contrast names the batch). I: no batch id at all. Expected: the experiments of A, C, H
        and I, with their batch ids (I keyed by its compound). Rationale: a batch is a "-" row only when no
        experiment of it has a hit that the page keeps."""
        u = lambda i, p: f'SRB.000000{i}.001.{p}_vs_DMSO'
        rep = pd.DataFrame([(u(1, 'P1'), 1, 'P1', 'Silent'), (u(1, 'P2'), 1, 'P2', 'Single (1)'),
                            (u(2, 'P1'), 2, 'P1', 'Low (2-10)'), (u(2, 'P2'), 2, 'P2', 'Silent'),
                            (u(3, 'P1'), 3, 'P1', 'Silent'), (u(4, 'P1'), 4, 'P1', 'Silent'), (u(5, 'P1'), 5, 'P1', 'Silent'),
                            (u(6, 'P1'), 6, 'P1', 'Silent'), (u(7, 'P1'), 7, 'P1', 'Silent'),
                            ('SRB.0000008.002_vs_SRB.0000008.002_complement_Pw20VD_WT', 8, 'Pw20VD_WT', None),
                            ('X123_vs_DMSO', 9, 'P1', None)],
                           columns=['uniquecontrast', 'compound', 'plate', 'activity'])
        rep['compound'] = rep['compound'].map(lambda i: f'SRB-000000{i}')
        uc2mbid = pd.Series({u(i, p): f'SRB-000000{i}-001' for i, p in [(1, 'P1'), (1, 'P2'), (2, 'P1'), (2, 'P2'),
                                                                        (3, 'P1'), (4, 'P1'), (5, 'P1'), (6, 'P1'), (7, 'P1')]})
        out = px.silent_experiments(rep, set(rep['uniquecontrast']) - {u(7, 'P1')}, {u(2, 'P1'), u(3, 'P1')}, uc2mbid,
                                    {f'SRB-000000{i}' for i in (1, 2, 3, 4, 5, 7, 8, 9)}, {'SRB-0000004-001'}, {'SRB-0000005'})
        # A (both experiments), C, H (the id from the contrast) and K (no id), in batch order
        self.assertEqual(out[['molecule_batch_id', 'compound', 'plate']].fillna('').values.tolist(),
                         [['SRB-0000001-001', 'SRB-0000001', 'P1'], ['SRB-0000001-001', 'SRB-0000001', 'P2'],
                          ['SRB-0000003-001', 'SRB-0000003', 'P1'], ['SRB-0000008-002', 'SRB-0000008', 'Pw20VD_WT'],
                          ['', 'SRB-0000009', 'P1']])
        # the REPORT activity stays as it is
        self.assertEqual(out['activity'].fillna('').tolist(), ['Silent', 'Single (1)', 'Silent', '', ''])


class TestValidationTargetRows(unittest.TestCase):
    """validation_target_rows: the REPORT `target` (';'-separated) gives one panel row per (target gene,
    contrast) that compounds_df does not hold yet and that the contrast measured. The key is the contrast,
    so each batch of a compound gets its own row."""

    def setUp(self):
        self.rep = pd.DataFrame({'uniquecontrast': ['u1', 'u2', 'u3', 'u4'], 'compound': ['C1', 'C1', 'C2', 'C3'],
                                 'plate': ['P1WT', 'P2WT', 'P1WT', 'P0'], 'target': ['G1; G2', 'G1', 'G1', None]})
        self.meas = pd.DataFrame({'genes': ['G1', 'G2', 'G1', 'G1', 'G1'], 'uniquecontrast': ['u1', 'u1', 'u2', 'u3', 'u4'],
                                  'logfc': [-0.5, 0.3, 0.1, -2.0, -1.0]})
        self.cdf = pd.DataFrame({'gene': ['G1'], 'uniquecontrast': ['u3']})   # G1 is already a hit in u3

    def test_rows(self):
        """u1 targets 'G1; G2' (split + strip), u2 is a second batch of C1 (its own contrast), u3 is already
        in the panel, u4 has no target -> rows (G1,u1), (G1,u2), (G2,u1) at their logfc."""
        out = px.validation_target_rows(self.rep, self.cdf, self.meas)
        # both genes of the ';' target, both batches of C1, nothing for u3 / u4
        self.assertEqual(sorted(zip(out['gene'], out['uniquecontrast'], out['logfc'])),
                         [('G1', 'u1', -0.5), ('G1', 'u2', 0.1), ('G2', 'u1', 0.3)])

    def test_unmeasured_gene_skipped(self):
        """A target gene that the contrast did not measure gives no row (it has no volcano point)."""
        out = px.validation_target_rows(self.rep.assign(target=['G1;G9', None, None, None]), self.cdf.iloc[:0], self.meas)
        # only G1 of 'G1;G9'
        self.assertEqual(out['gene'].tolist(), ['G1'])


class TestPlotVolcano(unittest.TestCase):
    """fn.plot_volcano (2026-10-26): `key` selects the rows, `sig_col` colours by a flag column, `gene` can be a list."""

    def test_flag_colour_key_and_gene_list(self):
        """Input: plate P1 with A (flag 1, logfc -0.5), B (flag 0, logfc -2, p 1e-6), C (flag 1, logfc +2) and D, plus
        a row on P2; the genes A, C and X (X not measured). Expected: only the P1 rows; with sig_col A is down and B
        grey; without it the thresholds apply (B down, A grey); A and C carry a label, X is skipped. Rationale: the
        notebook volcano colours by the database flag, as the interface does."""
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from python import functions as fn
        df = pd.DataFrame({'plate': ['P1'] * 4 + ['P2'], 'genes': ['A', 'B', 'C', 'D', 'A'],
                           'logfc': [-0.5, -2.0, 2.0, 0.1, -3.0], 'pvalue': [1e-10, 1e-6, 1e-4, 0.5, 1e-9],
                           'significant': [1, 0, 1, 0, 1]})
        fig, (ax, ax2) = plt.subplots(1, 2)
        agg = fn.plot_volcano(df, 'P1', ['A', 'C', 'X'], key='plate', sig_col='significant', ax=ax)
        fn.plot_volcano(df, 'P1', 'A', key='plate', ax=ax2)
        down = lambda a: sorted(a.collections[2].get_offsets()[:, 0].tolist())   # scatter order: ns, up, down
        texts = {t.get_text() for t in ax.texts}
        plt.close(fig)
        # only the P1 rows, with the flag
        self.assertEqual(sorted(agg['genes']), ['A', 'B', 'C', 'D'])
        self.assertIn('significant', agg.columns)
        # the flag colours A as down; the thresholds colour B as down
        self.assertEqual(down(ax), [-0.5])
        self.assertEqual(down(ax2), [-2.0])
        # the measured genes of the list carry a label
        self.assertEqual(texts, {'A', 'C'})


class TestVolcanoColour(unittest.TestCase):
    """px.volcano_colour (user decision 2026-10-23): the reference validation volcano colours only the tested
    targets with adjpval < 0.05, any logfc. The DG25VDA01WT case: MAP2K3 (logfc about -0.9) red, off-targets grey."""

    def test_targets_only_on_validation(self):
        """Input: a validation contrast (targets A;B) and a primary contrast (no target). Expected: on the
        validation contrast A (adjpval 0.01, logfc -0.9, not significant) colours, B (adjpval 0.2) and the
        significant non-target C do not; on the primary contrast the flag is `significant`. Rationale: the
        reference plot; primary volcanoes keep the platform flag."""
        meas = pd.DataFrame({'uniquecontrast': ['v', 'v', 'v', 'p', 'p'], 'genes': ['A', 'B', 'C', 'A', 'C'],
                             'significant': [0, 0, 1, 1, 0]}, index=[10, 11, 12, 13, 14])
        report = pd.DataFrame({'uniquecontrast': ['v', 'p'], 'target': ['A; B', None]})
        measure = pd.DataFrame({'adjpval': [0.01, 0.2, 1e-5, 1e-3, 0.5]}, index=[10, 11, 12, 13, 14])
        flag = px.volcano_colour(meas, report, measure, 0.05)
        # targets only on the validation contrast; the flag on the primary one
        self.assertEqual(flag.tolist(), [1, 0, 0, 1, 0])
        # the index of meas is kept
        self.assertEqual(flag.index.tolist(), [10, 11, 12, 13, 14])


class TestPlateReconstruction(unittest.TestCase):
    """Validation-only tranches omit the `plate` column; it's embedded in the uniquecontrast
    (…_complement_Pw144VM_BIND -> Pw144VMBIND). _plate_from_uc parses it and _ensure_plate fills a
    missing/NaN plate column from it, leaving existing plate values untouched."""

    def test_plate_from_uc(self):
        # stem + condition concatenated, matching the Pw###VM{WT,MLN,KO,BIND} convention
        self.assertEqual(px._plate_from_uc('SRB.0000519.002_vs_SRB.0000519.002_complement_Pw144VM_BIND'), 'Pw144VMBIND')
        self.assertEqual(px._plate_from_uc('x_vs_y_complement_Pw105VM_WT'), 'Pw105VMWT')
        # no _complement_ token -> None (not every contrast is a validation complement)
        self.assertIsNone(px._plate_from_uc('SRB.1_vs_SRB.2'))

    def test_ensure_plate_builds_missing_column(self):
        # no plate column at all -> build it wholly from the contrast
        df = pd.DataFrame({'uniquecontrast': ['a_vs_b_complement_Pw1_WT', 'a_vs_b_complement_Pw1_KO']})
        self.assertEqual(list(px._ensure_plate(df)['plate']), ['Pw1WT', 'Pw1KO'])

    def test_ensure_plate_fills_only_gaps(self):
        # existing plate values kept; only NaN rows are reconstructed
        df = pd.DataFrame({'plate': ['Pw9', None], 'uniquecontrast': ['x', 'a_vs_b_complement_Pw2_BIND']})
        self.assertEqual(list(px._ensure_plate(df)['plate']), ['Pw9', 'Pw2BIND'])


class TestStemSharedYmax(unittest.TestCase):
    """Validation-stem volcanoes (WT/MLN/KO/BIND + the attached primary) render on ONE shared y-max
    = the stem's tallest. _stem_shared_ymax returns {vk: ymax} only for the volcanoes scaled UP; the
    tallest keeps auto-scale (absent from the map -> its on-disk cache stays valid, no re-render)."""

    def test_shares_stem_max_and_skips_tallest(self):
        from python import functions as fn
        import numpy as np
        # one stem: compound C1 on plate-stem PwX with a tall WT (p=1e-8) + short KO (p=1e-2), + primary
        cdf = pd.DataFrame({'compound': ['C1', 'C1', 'C1'],
                            'plate': ['PwXWT', 'PwXKO', 'Pw00'],       # Pw00 = primary (non-validation)
                            'uniquecontrast': ['ucWT', 'ucKO', 'ucP'],
                            'is_primary': [False, False, True]})
        vsrc = pd.DataFrame({'compound': ['ucWT', 'ucKO', 'ucP'],       # vk lives in 'compound' (render slices it)
                             'pvalue': [1e-8, 1e-2, 1e-4],
                             'genes': ['G1', 'G1', 'G1'], 'logfc': [-2, -1, -1.5]})
        m = fn._stem_shared_ymax(cdf, vsrc, ['WT', 'MLN', 'KO', 'BIND'])
        tall = -np.log10(1e-8) * 1.05     # WT is tallest -> the shared max
        # WT is the tallest -> keeps auto (not overridden); KO + primary are scaled UP to WT's height
        self.assertNotIn('ucWT', m)
        self.assertAlmostEqual(m['ucKO'], tall, places=4)
        self.assertAlmostEqual(m['ucP'], tall, places=4)

    def test_noop_without_suffixes_or_df(self):
        from python import functions as fn
        # no compounds_df / no suffixes -> empty map (feature off, every volcano auto-scales)
        self.assertEqual(fn._stem_shared_ymax(None, None, ['WT']), {})
        self.assertEqual(fn._stem_shared_ymax(pd.DataFrame({'x': [1]}), None, ['WT']), {})

    def test_volcano_base_svg_honors_override(self):
        from python import functions as fn
        # a shallow volcano (p=1e-2 -> auto ymax ~2.1); the override must win and drive geom['ymax']
        # (which the client uses for ring fractions), never falling below the data's own max
        df = pd.DataFrame({'compound': ['uc', 'uc'], 'genes': ['G1', 'G2'],
                           'logfc': [-2.0, 2.0], 'pvalue': [1e-2, 1e-2], 'significant': [1, 1]})
        _, geom_auto = fn._volcano_base_svg(df, 'uc', key='compound')
        _, geom_ovr = fn._volcano_base_svg(df, 'uc', key='compound', ymax_override=40.0)
        # auto scales to the data; the override raises it to the shared stem max
        self.assertLess(geom_auto['ymax'], 40.0)
        self.assertEqual(geom_ovr['ymax'], 40.0)


class TestVolcanoDataHash(unittest.TestCase):
    """The base-volcano filename carries a hash of the experiment's data (2026-10-23). Before, the cache
    kept an image after its data changed: the DG25VDA01WT volcano still showed the p = 0 floor of the old parse."""

    def test_hash_follows_the_data(self):
        """Input: two experiments, then the same rows in another order, then one changed p-value. Expected:
        the order gives the same hash; the change gives a new hash for that experiment only, and a new filename.
        Rationale: a data change must render the volcano again; unchanged data must stay a cache hit."""
        from python import functions as fn
        vsrc = pd.DataFrame({'compound': ['uc1', 'uc1', 'uc2', 'uc2'], 'genes': ['G1', 'G2', 'G1', 'G2'],
                             'logfc': [-2.0, 0.1, -1.0, 0.3], 'pvalue': [1e-50, 0.5, 1e-3, 0.2], 'significant': [1, 0, 1, 0]})
        h = fn._volcano_data_hash(vsrc, ['uc1', 'uc2'])
        changed = vsrc.copy()
        changed.loc[0, 'pvalue'] = 1e-30
        h2 = fn._volcano_data_hash(changed, ['uc1', 'uc2'])
        name = lambda d: fn._volcano_base_cache_fname('uc1', (-8, 8), 350, data=d)
        # the row order does not change the hash
        self.assertEqual(fn._volcano_data_hash(vsrc.iloc[::-1], ['uc1', 'uc2']), h)
        # a changed p-value changes the hash of its experiment only
        self.assertNotEqual(h2['uc1'], h['uc1'])
        self.assertEqual(h2['uc2'], h['uc2'])
        # the filename follows the hash
        self.assertNotEqual(name(h['uc1']), name(h2['uc1']))
        self.assertEqual(name(h['uc1']), name(fn._volcano_data_hash(vsrc, ['uc1'])['uc1']))


class TestVolcanoGeneSearch(unittest.TestCase):
    """The volcano gene search (2026-11-04): the build writes the position of every measured gene in each
    volcano image, so the page can draw a pinned gene like a hit. The positions must agree with the image."""

    def setUp(self):
        self.vsrc = pd.DataFrame({
            'compound': ['A'] * 6 + ['B'] * 3,
            'genes': ['G1', 'G1', 'G2', 'G3', 'G4', 'G5', 'G1', 'G2', 'G4'],
            'logfc': [-2.0, -1.0, 0.5, 3.0, -0.2, 1.0, -1.5, 0.2, 2.5],
            'pvalue': [1e-6, 1e-4, 0.3, 1e-9, 0.8, 0.05, 1e-3, 0.4, 1e-5],
            'significant': [1, 1, 0, 1, 0, None, 1, 0, 1]})

    def test_positions_match_the_image(self):
        """Input: experiments A (G1 twice, G5 with no colour value) and B (no G3, G5; a stem y-max of 20).
        Expected: each gene sits within one quantum of its ring position on the rendered image; G5 (its only
        row dropped) is not in the index; B's missing genes are 255; the y-max is the image's. Rationale: the
        dot must hit the grey point."""
        from python import functions as fn
        genes, images, ymax, q = fn._volcano_gene_positions(self.vsrc, {'a.svg': 'A', 'b.svg': 'B'},
                                                            stem_ymax={'B': 20.0})
        L, B, R, T = fn._VOLCANO_AXRECT
        for j, (vk, ov) in enumerate([('A', None), ('B', 20.0)]):
            _svg, geom = fn._volcano_base_svg(self.vsrc.dropna(), vk, key='compound', ymax_override=ov)
            # the image's y-max
            self.assertAlmostEqual(ymax[j], geom['ymax'])
            for g in geom['xy']:
                fx, fy = fn._ring_frac(geom, g)
                ax, ay = q[j, genes.index(g)] / 254
                # x and y agree with the ring position within one quantum
                self.assertAlmostEqual(L + ax * (R - L), fx, delta=(R - L) / 254)
                self.assertAlmostEqual(1 - (B + ay * (T - B)), fy, delta=(T - B) / 254)
        # a row with no colour value is dropped, as in the image, so G5 (no other row) is not in the index
        self.assertNotIn('G5', genes)
        # a gene not in B is not measured there
        self.assertEqual(q[1, genes.index('G3')].tolist(), [255, 255])

    def test_gene_index_only_grows(self):
        """Input: an index that already holds 'ZZZ'. Expected: the index keeps 'ZZZ' first and adds the new
        genes sorted at its end. Rationale: a file written earlier must stay valid."""
        from python import functions as fn
        genes, *_ = fn._volcano_gene_positions(self.vsrc, {'a.svg': 'A'}, ['ZZZ'])
        # the old index first, then the new genes sorted
        self.assertEqual(genes, ['ZZZ', 'G1', 'G2', 'G3', 'G4'])

    def test_files_written_once(self):
        """Input: two images, then the same call again, then a third image. Expected: one file per image named
        <hash>.<index id>.js that decodes to the positions; the second call writes nothing; the third writes
        only the new image. Rationale: a build after a data change writes files for new images only."""
        import base64, re, tempfile
        from python import functions as fn
        d = tempfile.mkdtemp()
        vs = pd.concat([self.vsrc, self.vsrc.assign(compound='C')])
        meta = fn._write_volcano_gene_files(d, vs, {'a1.svg': 'A', 'b2.svg': 'B'})
        path = lambda f: os.path.join(d, 'gpos', f'{f}.{meta["id"]}.js')
        txt = open(path('a1')).read()
        row = base64.b64decode(re.search(r'"([A-Za-z0-9+/=]+)"\);', txt).group(1))
        genes, _, _, q = fn._volcano_gene_positions(vs, {'a1.svg': 'A'}, meta['genes'])
        # the file holds the image name and the positions of every gene of the index
        self.assertTrue(txt.startswith('window.__vposAdd && __vposAdd("a1.svg", '))
        self.assertEqual(row, q[0].tobytes())
        # the page metadata
        self.assertEqual(meta['genes'], genes)
        self.assertEqual(meta['axrect'], list(fn._VOLCANO_AXRECT))
        t0 = os.path.getmtime(path('a1'))
        meta2 = fn._write_volcano_gene_files(d, vs, {'a1.svg': 'A', 'b2.svg': 'B', 'c3.svg': 'C'})
        # the same index; the old file is not written again; the new image gets its file
        self.assertEqual(meta2['id'], meta['id'])
        self.assertEqual(os.path.getmtime(path('a1')), t0)
        self.assertTrue(os.path.exists(path('c3')))


class TestRender(unittest.TestCase):
    """End-to-end render: build_interface writes the HTML, data.js and volcano SVGs."""

    @classmethod
    def setUpClass(cls):
        cls.params, cls.data, cls.output = _pipeline()
        cls.out_dir = 'tmp/out_test'
        cls.output.build_interface(cls.data, cls.params, cls.out_dir)

    def test_html_written(self):
        """The interface HTML and its deferred data.js are written under output_dir."""
        base = os.path.join(self.out_dir, 'interfaces')
        # the main document exists
        self.assertTrue(os.path.exists(os.path.join(base, 'Serac_Px_interface.html')))
        # the deferred data blob exists
        self.assertTrue(os.path.exists(os.path.join(base, 'Serac_Px_interface_data.js')))

    def test_labels_toggle_and_dependent_on_top_wired(self):
        """The DISPLAY row carries the Labels eye toggle, and the client JS carries both the
        label-hiding rule (hideOtherLabels) and the 2D dependent-on-top depth bump (_depthX).
        Guards against the wiring being dropped from the injected interface HTML."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the eye toggle element is present in the panel markup
        self.assertIn('id="label-toggle"', html)
        # labels-hiding flag + the refreshLabels dependent-only guard are emitted
        self.assertIn('hideOtherLabels', html)
        # the 2D depth-bump helper that brings FBXO31-dependent circles to the front is emitted
        self.assertIn('_depthX', html)
        # the V-mode legend key follows its Target-validation tickbox (untick -> key removed)
        self.assertIn('syncValLegendFromTicks', html)
        # the 2D labels-off leader-line declutter is emitted
        self.assertIn('declutterLabels', html)

    def test_plot_png_button(self):
        """Input: the rendered page. Expected: the DISPLAY row ends with the PNG button (the volcano download icon);
        the client JS opens the save dialog at the click, renders the figure at PNG_DPI / 96 (the gl3d scene too),
        draws the HTML size key on the image and cuts the white margin. Rationale: user request 2026-11-25, a PNG of
        the Explorer plot."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the button in the Display row
        self.assertIn('<button type="button" class="disp-dl" id="plot-dl"', html)
        # the save dialog opens at the click, before the image
        self.assertIn('window.showSaveFilePicker({suggestedName: name, types: types})', html)
        # the figure renders at PNG_DPI / 96, the gl3d scene too
        self.assertIn('k = PNG_DPI / 96', html)
        self.assertIn('config: {plotGlPixelRatio: k}}', html)
        # the size key goes on the image, and the white margin goes off
        self.assertIn('if (key) drawKey(c, key, kx, ky);', html)
        self.assertIn('cv = trimWhite(cv, 16 * k);', html)

    def test_modebar_docked_above_size_key(self):
        """Input: the rendered page. Expected: each dock of the size key also docks the Plotly modebar just above it
        (else above the gene legend), kept inside the window, and the modebar tips open upward. Rationale: user
        request 2026-11-25; the modebar sat at the right edge of the 1500 px figure, far from the legend."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # every dock of the size key also docks the modebar
        self.assertIn('if (!sizeEl || sizeEl.style.display === "none") return positionModebar();', html)
        # the modebar goes just above the size key, inside the window
        self.assertIn('mb.style.top = Math.max(2, r.top - b.top - mb.offsetHeight - 6) + "px";', html)
        self.assertIn('Math.min(r.left, window.innerWidth - mb.offsetWidth - 12)', html)
        # the tips open upward, so the size key does not hide them
        self.assertIn('.modebar [data-title]:after { top: auto; bottom: 110%; }', html)

    def test_modebar_camera_saves_plot_only(self):
        """Input: the rendered page and its data file. Expected: the modebar camera is a custom button that saves the
        plot only (no gene legend, the on-screen margins, no size key), and both PNG exports carry a pHYs chunk at
        PNG_DPI (default 300). Rationale: user request 2026-11-25; Plotly's camera saved the whole figure at 96 dpi."""
        d = os.path.join(self.out_dir, 'interfaces')
        html = open(os.path.join(d, 'Serac_Px_interface.html')).read()
        js = open(os.path.join(d, 'Serac_Px_interface_data.js')).read()
        # the camera is the custom plot-only button
        self.assertIn('[{name: "plotOnly", title: "Save the plot only as a PNG (" + PNG_DPI + " dpi)", icon: Plotly.Icons.camera,', html)
        self.assertIn('click: function (g, e) { savePngHook(true, e.currentTarget); }}],', html)
        # plot only: no gene legend, the on-screen margins, no size key
        self.assertIn('if (only) Object.assign(lay, {showlegend: false, margin: {l: s.l, r: s.r, t: s.t, b: s.b, autoexpand: false}});', html)
        self.assertIn('key = !only && sizeEl', html)
        # the PNG carries its dpi in a pHYs chunk just after IHDR
        self.assertIn('return new Blob([blob.slice(0, 33), ch, blob.slice(33)], {type: "image/png"});', html)
        self.assertIn('.then(tagDpi);', html)
        # the dpi comes from the build (config PNG_DPI, default 300)
        self.assertIn('window.__PNG_DPI__ = 300.0;', js)

    def test_pin_search_pastes_a_list(self):
        """Input: the rendered page. Expected: a paste of more than one name into the pin search pins every gene or
        compound that it names (the exact-name rule of Enter, any case) with one redraw, and a note gives the count
        and the names not found; one name keeps the autocomplete. Rationale: user request 2026-11-25 ("BRAF, EGFR")."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the placeholder tells the user about the list
        self.assertIn('placeholder="search or paste a list to pin…"', html)
        # a paste with a separator is a list; one name keeps the autocomplete
        self.assertIn('searchEl.addEventListener("paste", function (e) {', html)
        self.assertIn('if (!/[^\\w.\\-]/.test(t)) return;', html)
        # each name follows the Enter rule, and the pins redraw one time
        self.assertIn('t.split(/[^\\w.\\-]+/).filter(Boolean).forEach(function (q) {', html)
        self.assertIn('if (chs.length) { redrawPins(); renderBox(); }', html)
        # the note gives the count and the names not found
        self.assertIn('" pinned" + (miss.length ? " · not found: " + miss.join(", ") : "")', html)

    def test_controls_shown_by_default(self):
        """Config CONTROLS_ON (2026-10-26): absent or true -> the control tickbox starts ticked (the CONTROLS compounds
        show); false -> it starts unticked. Before, build_interface always passed control_default_on=False."""
        import tempfile
        js = lambda d: open(os.path.join(d, 'interfaces', 'Serac_Px_interface_data.js')).read()
        had, saved = hasattr(self.params, 'CONTROLS_ON'), getattr(self.params, 'CONTROLS_ON', None)
        tmp = tempfile.TemporaryDirectory()
        try:
            self.params.CONTROLS_ON = False
            self.output.build_interface(self.data, self.params, tmp.name)
            off = js(tmp.name)
        finally:
            if had:
                self.params.CONTROLS_ON = saved
            else:
                del self.params.CONTROLS_ON
            tmp.cleanup()
        # the fixture config has no CONTROLS_ON: the controls show on load
        self.assertIn('window.__CONTROL_DEFAULT_ON__ = true;', js(self.out_dir))
        # CONTROLS_ON: false hides them on load
        self.assertIn('window.__CONTROL_DEFAULT_ON__ = false;', off)

    def test_compound_peek_stays_under_the_pointer(self):
        """The compound row keeps its own width at the right edge of the panel, and the volcano peek closes only when
        the pointer leaves the whole panel (2026-10-23). Before, the panel grew to the left when the volcanoes
        opened, the cells moved under the pointer, and leaving the row closed the peek. A headless-Chrome check
        (scratchpad hover_test.py) showed: cells moved 198 px before, 0 px after."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the row stays at the right, at its own width
        self.assertIn('width: fit-content; max-width: 100%; margin-left: auto;', html)
        # the peek closes on leaving the panel, not the row
        self.assertIn('box.addEventListener("mouseleave"', html)
        self.assertNotIn('row.addEventListener("mouseout"', html)

    def test_loading_screen_first(self):
        """The loading screen comes right after <body>, before plotly.min.js and the figure, so it
        paints first and covers the raw first render; the client JS removes it on window load."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the loading screen is the first thing in <body>
        self.assertTrue(html.split('<body>', 1)[1].lstrip().startswith('<style>\n  #px-loading'))
        # it comes before the plotly.js script and the inline Plotly.newPlot figure
        self.assertLess(html.index('id="px-loading"'), html.index('src="plotly.min.js"'))
        self.assertLess(html.index('id="px-loading"'), html.index('Plotly.newPlot('))
        # the removal hook (window load + Plotly quiet) is emitted once
        self.assertEqual(html.count('gd.on("plotly_afterplot", wait)'), 1)

    def test_one_validation_block_wired(self):
        """The Plates filter puts all validation stems in ONE block labelled 'validation', with no date
        (user request 2026-11-04; before, one block per date), and orders the stems by plate number."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # one block holds every validation stem
        self.assertIn('var html = valGroups.length ? validationBlock(valGroups) : "";', html)
        # the per-date grouping is gone
        self.assertNotIn('valByDate', html)
        # the block label carries no date
        self.assertIn('class="pf-date-all">validation\'\n', html)
        # stems sort by plate number (Pw10 before Pw107)
        self.assertIn('a.localeCompare(b, undefined, {numeric: true})', html)

    def test_plate_link_wired(self):
        """A link #Plate=20261006 / #Plate=validation20261006 selects plates by the SHOW_PLATE rule
        (2026-10-12). Checks that the page carries: the Plate= alias of p=, the entry rule (date block,
        validation block, plate name), the hashchange listener, and a Link button that does not re-apply."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # Plate= / Plates= (any case) map to p=
        self.assertIn(".toLowerCase().replace(/^plates?$/, 'p')", html)
        # the entry rule: an optional validation prefix + a YYYYMMDD or YYYY-MM-DD date (single backslashes in the page)
        self.assertIn(r"match(/^(validation[-_]?)?(\d{4})-?(\d{2})-?(\d{2})$/i)", html)
        # 'validation' alone names all validation plates (2026-11-04)
        self.assertIn(r"if (/^validation$/i.test(entry.replace(/[\s+]/g, ''))) return all.filter(isValidationPlate);", html)
        # a link pasted into an open tab applies
        self.assertIn('window.addEventListener("hashchange"', html)
        # the Link button writes the hash without firing hashchange
        self.assertIn('history.replaceState(null, "", "#" + buildHash())', html)
        # an entry loses its spaces at the ends ('Plate=A, B'), and a plate name matches in any case (2026-12-03)
        self.assertIn('return decodeURIComponent(x).trim();', html)
        self.assertIn('if (!m) return all.filter(function(p) { return p.toUpperCase() === entry.toUpperCase(); });', html)
        # a link with a matched plate ticks the Compound tab "Explorer plates" box, unless it holds cp=0
        self.assertIn("sess.cmpPlates = !/^(0|false|off|no)$/i.test(q.cp || '');", html)
        self.assertIn('if (typeof s.cmpPlates === "boolean") cmpPl.checked = s.cmpPlates;', html)
        # the Link button writes cp=0 when the box is off
        self.assertIn("if (on.length && !cmpPl.checked) parts.push('cp=0');", html)
        # an open Compound tab takes the plates of a new link
        self.assertIn('if (ctDrawn && document.body.classList.contains("tab-cmp")) ctShow();', html)

    def test_labels_link_wired(self):
        """A link #Labels=false (also off / 0 / no) starts the Labels eye shut; #Labels=true opens it
        (2026-10-12). The link goes through the session apply(), and the Link button writes labels= when
        the eye differs from the config default (LABELS_ON)."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the hash key and its false values
        self.assertIn("if ('labels' in q) sess.labels = !/^(false|0|off|no)$/i.test(q.labels);", html)
        # the session apply sets the eye through the hook
        self.assertIn('if (typeof s.labels === "boolean") setLabelsHook(s.labels);', html)
        # the hook is declared before the Labels block assigns it (a later var would reset it)
        self.assertLess(html.index('var setLabelsHook = function() {};'),
                        html.index('setLabelsHook = function(on) { hideOtherLabels = !on; apply(); };'))
        # the Link button keeps a non-default eye state
        self.assertIn("parts.push('labels=' + !hideOtherLabels)", html)

    def test_other_link_wired(self):
        """A link #Other=false (also off / 0 / no) hides the V-mode "other" genes, as a click on the "other"
        legend key does, so only the FBXO31 genes show; #Other=true shows them again (2026-10-27). The link
        goes through the session apply(), and the Link button writes other=false while they are hidden."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the hash key and its false values
        self.assertIn("if ('other' in q) sess.other = !/^(false|0|off|no)$/i.test(q.other);", html)
        # a hash with only this key is a recognised link
        self.assertIn("'cm', 'labels', 'other'].some(", html)
        # the session apply sets the category through the hook, before it re-runs the mask
        self.assertIn('if (typeof s.other === "boolean") setOtherHook(s.other);', html)
        # the hook is declared before the range block assigns it (a later var would reset it)
        self.assertLess(html.index('var setOtherHook = function() {};'),
                        html.index('setOtherHook = function(on) { valCatShown.rest = on; _syncValLegendDim(); };'))
        # the Link button keeps the hidden state
        self.assertIn("if (valCatShown.rest === false) parts.push('other=false');", html)

    def test_volcanoes_written(self):
        """At least one volcano SVG is rendered into volcanoes_px/."""
        vdir = os.path.join(self.out_dir, 'interfaces', 'volcanoes_px')
        # volcanoes directory has SVG output
        self.assertTrue(os.path.isdir(vdir))
        self.assertTrue(any(f.endswith('.svg') for f in os.listdir(vdir)))

    def test_stem_trace_survives_panels_cache(self):
        """Gene-linking (__STEM_TRACE__) must be built on BOTH the fresh-render and the
        panels-cache path. IFACE_OVERWRITE=false loads cached panels but must still emit the
        cross-plate trace positions (regression: the build used to be skipped on the cache path,
        shipping an empty map and silently disabling the WT/MLN/KO gene-linking)."""
        import re
        out = 'tmp/out_cache_test'
        dj = os.path.join(out, 'interfaces', 'Serac_Px_interface_data.js')

        def stem_total():
            js = open(dj).read()
            m = re.search(r'__STEM_TRACE__ = JSON\.parse\("(.*?)"\);', js, re.S)
            st = json.loads(json.loads('"' + m.group(1) + '"'))
            return sum(len(v) for v in st.values())

        saved = self.params.IFACE_OVERWRITE
        try:
            self.params.IFACE_OVERWRITE = True            # fresh render: writes panels.json + ring_pos.json
            self.output.build_interface(self.data, self.params, out)
            fresh = stem_total()
            self.params.IFACE_OVERWRITE = False           # cache load: must rebuild the trace from cache
            self.output.build_interface(self.data, self.params, out)
            cached = stem_total()
        finally:
            self.params.IFACE_OVERWRITE = saved
        # the fresh render emits trace positions
        self.assertGreater(fresh, 0)
        # the cache path emits the SAME positions (not an empty map)
        self.assertEqual(cached, fresh)

    def test_volcano_rerenders_on_data_change(self):
        """Input: builds into one output folder: the same data two times, then one changed logfc in one
        experiment. Expected: the second build renders no volcano; the third renders only that experiment,
        under a new filename. Rationale: the 2026-10-23 stale image (the cache ignored the data)."""
        import contextlib, io, re, tempfile
        tmp = tempfile.TemporaryDirectory()                # empty: positions.json holds only this build's experiments
        out = tmp.name
        vdir = os.path.join(out, 'interfaces', 'volcanoes_px')
        meas = self.output.meas

        def build():
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.output.build_interface(self.data, self.params, out)
            n = int(re.search(r'([\d,]+) base\(s\) rendered', buf.getvalue()).group(1).replace(',', ''))
            return n, {f for f in os.listdir(vdir) if f.endswith('.svg')}

        saved_ow, saved_logfc = self.params.IFACE_OVERWRITE, meas['logfc'].copy()
        try:
            self.params.IFACE_OVERWRITE = True
            build()
            n_same, files_same = build()
            vk = sorted(json.load(open(os.path.join(vdir, 'positions.json'))))[0]
            meas.loc[meas.index[meas['uniquecontrast'].astype(str) == vk][0], 'logfc'] += 0.01
            n_changed, files_changed = build()
        finally:
            self.params.IFACE_OVERWRITE = saved_ow
            meas['logfc'] = saved_logfc
            tmp.cleanup()
        # the same data renders nothing again
        self.assertEqual(n_same, 0)
        # one changed experiment renders one volcano, under one new filename
        self.assertEqual(n_changed, 1)
        self.assertEqual(len(files_changed - files_same), 1)

    def test_volcano_base_dedup(self):
        """Base-dedup: many (gene,plate) cells share ONE per-experiment base SVG (keyed by
        experiment, not focal gene), and each cell carries its focal-gene ring position pl[9]
        for the client to draw the ring. Guards against regressing to one baked file per cell."""
        import re, os
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        m = re.search(r'__GENE_COMPOUNDS__ = JSON\.parse\("(.*?)"\);', js, re.S)
        gc = json.loads(json.loads('"' + m.group(1) + '"'))
        cells, bases, with_pos = 0, set(), 0
        for entries in gc.values():
            for t in entries:
                if isinstance(t, list) and len(t) > 3 and isinstance(t[3], list):
                    for pl in t[3]:
                        cells += 1
                        if pl[2]:
                            bases.add(pl[2])
                        # pl[9] = [fx, fy] focal-gene ring position (fraction of the base image)
                        if len(pl) > 9 and pl[9]:
                            with_pos += 1
                            self.assertEqual(len(pl[9]), 2)
                            self.assertTrue(all(0.0 <= c <= 1.0 for c in pl[9]))
        # cells exist and share far fewer base images than there are cells (the dedup)
        self.assertGreater(cells, 0)
        self.assertLess(len(bases), cells)
        # every real cell carries a ring position
        self.assertGreater(with_pos, 0)
        # positions.json persisted for cached-base re-runs
        self.assertTrue(os.path.exists(os.path.join(
            self.out_dir, 'interfaces', 'volcanoes_px', 'positions.json')))

    def test_stem_trace_links_genes_across_conditions(self):
        """The WT/MLN/KO cross-plate gene-linking must survive the render-dedup: every
        __STEM_TRACE__ position must come from the NEW fixed-geometry base+overlay render
        (square image -> aspect 1.0, fractions in [0,1]), and at least one gene must appear
        in >=2 validation contrasts so a hover can draw a line between its conditions.
        Regression guard: analytic ring positions (not the old matplotlib ring-path bbox)
        feed the trace, and no stale non-square ring_pos entries leak in."""
        import re
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        m = re.search(r'__STEM_TRACE__ = JSON\.parse\("(.*?)"\);', js, re.S)
        st = json.loads(json.loads('"' + m.group(1) + '"'))
        positions = [p for genes in st.values() for p in genes.values()]
        # the trace is populated (validation stems exist in the fixture)
        self.assertGreater(len(positions), 0)
        # every position is [fx, fy, aspect, isHit] from the fixed-geometry square image
        for fx, fy, aspect, _hit in positions:
            self.assertTrue(0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0)   # in-image fraction
            self.assertAlmostEqual(aspect, 1.0, places=3)            # square (new geometry, not stale tight-crop)
        # at least one gene is present in >=2 contrasts -> its conditions can be linked
        from collections import Counter
        gene_contrasts = Counter(g for genes in st.values() for g in genes)
        self.assertTrue(any(c >= 2 for c in gene_contrasts.values()))

    def test_primary_screen_linked_in_render(self):
        """The attached primary-screen volcano reaches the client as a stem cell: its plate row
        carries pl[10]==1 (primary flag) + pl[7] (contrast id), that contrast is in __STEM_TRACE__
        (so the hover-trace links primary->WT->KO), and the client grouping code is present.
        Fixture: SRB-0000006 / G_00000 is a primary-screen hit on Pw00 alongside the Pw10/Pw11 stems."""
        import re
        base = os.path.join(self.out_dir, 'interfaces')
        js = open(os.path.join(base, 'Serac_Px_interface_data.js')).read()
        code = open(os.path.join(base, 'Serac_Px_interface.html')).read() + js

        def grab(name):
            m = re.search(r'__' + name + r'__ = JSON\.parse\("(.*?)"\);', js, re.S)
            return json.loads(json.loads('"' + m.group(1) + '"'))
        comp = next(e for e in grab('GENE_COMPOUNDS')['G_00000'] if e[0] == 'SRB-0000006')
        prim = [pl for pl in comp[3] if len(pl) > 10 and pl[10] == 1]
        # exactly one plate row is flagged primary, on Pw00, carrying a contrast id for the trace
        self.assertEqual(len(prim), 1)
        self.assertEqual(prim[0][0], 'Pw00')
        self.assertTrue(prim[0][7])
        # that contrast (with G_00000) is in the stem trace -> links to the WT/KO conditions on hover
        st = grab('STEM_TRACE')
        self.assertIn(prim[0][7], st)
        self.assertIn('G_00000', st[prim[0][7]])
        # the client grouping/visibility code for primary cells is present
        for tok in ('isPrimaryPlate', 'vprimary', 'primary screen'):
            self.assertIn(tok, code)

    def test_nonsignificant_primary_shows_location(self):
        """A gene not significant in the primary screen still shows its location: every ride-along
        primary cell (is_primary + is_completion, pl[10]==1 & pl[6]) must carry a ring position pl[9].
        Regression guard for the base-dedup cache — primary genes newly attached to an already-cached
        base must trigger a re-render (focal-set grew) so their positions get recorded, else their
        location would silently go missing on rebuilds over an existing volcanoes_px."""
        import re
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        gc = json.loads(json.loads('"' + re.search(r'__GENE_COMPOUNDS__ = JSON\.parse\("(.*?)"\);', js, re.S).group(1) + '"'))
        ride = with_ring = 0
        for entries in gc.values():
            for e in entries:
                if not (isinstance(e, list) and e and e[0] != '__META__' and len(e) > 3 and isinstance(e[3], list)):
                    continue
                for pl in e[3]:
                    if len(pl) > 10 and pl[10] == 1 and pl[6]:   # primary ride-along (gene not significant here)
                        ride += 1
                        with_ring += 1 if pl[9] else 0
        # the fixture produces many non-significant primary ride-alongs...
        self.assertGreater(ride, 0)
        # ...and every one shows its location (ring position recorded)
        self.assertEqual(with_ring, ride)

    def test_gene_size_buckets(self):
        """Dots are sized by #compounds each gene is significant in. The config's
        GENE_SIZE_BUCKETS must reach the client as __SIZE_BUCKETS__, and every plotted
        gene must be assigned one of those bucket sizes in __GENE_SIZE__."""
        import re
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()

        def grab(name):
            m = re.search(r'__' + name + r'__ = JSON\.parse\("(.*?)"\);', js, re.S)
            return json.loads(json.loads('"' + m.group(1) + '"'))
        buckets, gene_size = grab('SIZE_BUCKETS'), grab('GENE_SIZE')
        # the config value (set in make_synthetic) is what reached the client
        self.assertEqual(buckets, [5, 7, 9, 11, 13, 16])
        # every plotted gene got a size, and it's always one of the buckets
        self.assertGreater(len(gene_size), 0)
        self.assertTrue(set(gene_size.values()) <= set(buckets))
        # sizing is not degenerate: more than one bucket is actually used
        self.assertGreater(len(set(gene_size.values())), 1)

    def test_ring_underlay(self):
        """Thick dot rings are drawn as an underlay dot (gl3d caps marker outline width). The
        config GENE_RING_PX must reach the client as __RING_PX__, and the two ring-underlay
        traces must be emitted: __AREA_RING_TRACE__ right after the backdrop (index 1) and
        __PIN_RING_TRACE__ immediately before the pin fill trace."""
        import re
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()

        def num(name):
            m = re.search(r'window\.__' + name + r'__ = ([0-9.]+);', js)
            return float(m.group(1)) if m else None
        # the config ring thickness (set in make_synthetic) reached the client
        self.assertEqual(num('RING_PX'), 5.0)
        # area ring underlay renders right after the backdrop, before every fill trace
        self.assertEqual(num('AREA_RING_TRACE'), 1.0)
        # pin ring underlay is emitted and sits just below (before) the pin fill trace
        self.assertEqual(num('PIN_RING_TRACE'), num('PIN_TRACE') - 1)

    def test_z_fit_pad(self):
        """The MS (z) axis top follows the genes that show: config Z_FIT_PAD reaches the client as
        __RANGES__.zFitPad, and the page sets the z range from the shown genes + pins before each redraw
        that can change them (applyRanges, a pin change, a legend toggle)."""
        import re
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        m = re.search(r'window\.__RANGES__ = JSON\.parse\("(.*?)"\);', js, re.S)
        # the config margin (set in make_synthetic) reached the client
        self.assertEqual(json.loads(json.loads('"' + m.group(1) + '"'))['zFitPad'], 0.08)
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # applyRanges fits z before its redraw
        self.assertIn('fitZ();\n        Plotly.redraw(gd);', html)
        # a pin change fits z before its redraw
        self.assertIn('fitZHook();            // a pin above the z top raises it\n          Plotly.redraw(gd);', html)
        # a legend toggle redraws only when the z range changed
        self.assertIn('if (fitZ()) Plotly.redraw(gd);', html)

    def test_dev_tag(self):
        """The dev site (2026-11-09): the URL path of config PUBLISH_DEV_URL reaches the client as __DEV_PATH__,
        and the page shows the DEV tag only under that path. Rationale: the promote pushes the same build to
        production, so the build cannot hold the tag itself."""
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        # the path of the config dev URL reached the client
        self.assertIn('window.__DEV_PATH__ = "/dev/Px_interface/";', js)
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the tag shows only when the page URL starts with the dev path
        self.assertIn('if (!p || location.pathname.indexOf(p) !== 0) return;', html)
        # the tab title starts with DEV
        self.assertIn('document.title = "DEV - "', html)

    def test_volcano_gene_search_files(self):
        """The volcano gene search (2026-11-04): data.js carries __VPOS__ (index id, genes, axes rect, x range),
        every volcano image of the panels has its position file gpos/<hash>.<id>.js, and the page carries the
        search bar, the position loader and a download icon on each volcano."""
        import re
        out = os.path.join(self.out_dir, 'interfaces')
        js = open(os.path.join(out, 'Serac_Px_interface_data.js')).read()
        vpos = json.loads(json.loads('"' + re.search(r'window\.__VPOS__ = JSON\.parse\("(.*?)"\);', js, re.S).group(1) + '"'))
        gc = json.loads(json.loads('"' + re.search(r'__GENE_COMPOUNDS__ = JSON\.parse\("(.*?)"\);', js, re.S).group(1) + '"'))
        images = {r[2] for es in gc.values() for e in es if isinstance(e[3], list) for r in e[3] if r[2]}
        # the page metadata: an index with genes, the image geometry
        self.assertTrue(vpos['id'] and vpos['genes'])
        self.assertEqual(vpos['xlim'], [-8.0, 8.0])
        # one position file per volcano image of the panels
        self.assertGreater(len(images), 0)
        missing = [f for f in images if not os.path.exists(
            os.path.join(out, 'volcanoes_px', 'gpos', f'{f[:-4]}.{vpos["id"]}.js'))]
        self.assertEqual(missing, [])
        html = open(os.path.join(out, 'Serac_Px_interface.html')).read()
        # the search bar under the ligand row, and the loader of the position files
        self.assertIn('id="ifx-vsearch"', html)
        self.assertIn('window.__vposAdd = function(fn, ymax, b64)', html)
        # the download icon on each volcano
        self.assertIn('<span class="vdl" title="Save this volcano as PNG">', html)


    def test_ms_score_platerows(self):
        """The MS slider filters each compound experiment by its own MS score, and the dot's z stays fixed.
        Every real plate-row in the injected panel must carry a numeric MS at index 8, and the client must wire
        that value into the per-entry filter (msOk / msLo / msHi), with no range test on the dot's z."""
        import re
        js = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        m = re.search(r'__GENE_COMPOUNDS__ = JSON\.parse\("(.*?)"\);', js, re.S)
        gc = json.loads(json.loads('"' + m.group(1) + '"'))
        vals, real_rows = [], 0
        for entries in gc.values():
            for t in entries:
                if isinstance(t, list) and len(t) > 3 and isinstance(t[3], list):
                    for pl in t[3]:
                        if not pl[6]:              # skip completion rows (null MS by design)
                            real_rows += 1
                            if pl[8] is not None:
                                vals.append(pl[8])
        # real plate-rows exist and carry a numeric MS at index 8
        self.assertGreater(real_rows, 0)
        self.assertEqual(len(vals), real_rows)
        self.assertTrue(all(isinstance(v, (int, float)) for v in vals))
        # the client filter is wired: msOk() gated on the msLo/msHi window
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        self.assertIn('function msOk(pl)', html)
        self.assertIn('msLo = b.z[0]', html)
        # the dot's fixed z is not range-tested
        self.assertNotIn('o.z[k] >= b.z[0]', html)


class TestFbxo31IndependentTicked(unittest.TestCase):
    """FBXO31_INDEPENDENT_TICKED controls the target-validation filter's default tick state.
    false -> the interface opens with only the 'FBXO31 dependent' box ticked (independent genes
    hidden on load, still toggle-able), injected as __VALIDATION_DEFAULTS__; true/absent -> both
    boxes ticked (__VALIDATION_DEFAULTS__ = null)."""

    def _defaults_line(self, out_dir):
        import re
        js = open(os.path.join(out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        return re.search(r'window\.__VALIDATION_DEFAULTS__ = (.*?);', js).group(1)

    def test_independent_unticked_when_false(self):
        params, data, output = _pipeline()
        params.FBXO31_INDEPENDENT_TICKED = False
        output.build_interface(data, params, 'tmp/out_indep_off')
        line = self._defaults_line('tmp/out_indep_off')
        # only the dependent box is ticked on load; independent is excluded
        self.assertIn('FBXO31 dependent', line)
        self.assertNotIn('FBXO31 independent', line)

    def test_both_ticked_when_true(self):
        params, data, output = _pipeline()
        params.FBXO31_INDEPENDENT_TICKED = True
        output.build_interface(data, params, 'tmp/out_indep_on')
        # None -> both boxes ticked (no default filter injected)
        self.assertEqual(self._defaults_line('tmp/out_indep_on'), 'null')


class TestFilterDefaults(unittest.TestCase):
    """The config filter defaults reach the page: SHOW_PLATE 'validation <date>' ticks that validation
    block (the JS no longer forces validation plates off), ACTIVITY_DEFAULTS picks the Activity boxes,
    ACTIVITY_NO_LEVEL false starts the Compound tab "no level" box unticked,
    an empty DEPMAP/CONF/LOF_DEFAULTS ticks every box (injected null, not []), LABELS_ON false
    starts the Labels eye toggle off, and Z_FIT_PAD null keeps the z axis on all genes."""

    @classmethod
    def setUpClass(cls):
        import copy
        params, data, output = _pipeline()
        params = copy.copy(params)                      # the cached params keep the fixture values
        cls.stem = ['Pw10KO', 'Pw10MLN', 'Pw10WT']
        params.SHOW_PLATE = ['validation ' + min(output.plate2date[p] for p in cls.stem).replace('-', '')]
        params.ACTIVITY_DEFAULTS = ['Single', 'Low']
        params.ACTIVITY_NO_LEVEL = False
        params.DEPMAP_DEFAULTS, params.CONF_DEFAULTS, params.LOF_DEFAULTS = [], [], []
        params.LABELS_ON = False
        params.Z_FIT_PAD = None
        output.build_interface(data, params, 'tmp/out_filter_defaults')
        with open('tmp/out_filter_defaults/interfaces/Serac_Px_interface_data.js') as f:
            cls.js = f.read()
        with open('tmp/out_filter_defaults/interfaces/Serac_Px_interface.html') as f:
            cls.html = f.read()

    def _inj(self, name):
        """window.__<name>__ in the data file: None for null, else the JSON.parse("...") payload."""
        import re
        v = re.search(rf'window\.__{name}__ = (.*?);\n', self.js).group(1)
        return None if v == 'null' else json.loads(json.loads(v[len('JSON.parse('):-1]))

    def test_validation_block_ticked(self):
        """SHOW_PLATE ['validation <first date of the Pw10 stem>'] -> __PLATE_DEFAULTS__ holds the whole
        Pw10 stem and validation plates only (no date block is named, so no primary plate ticks)."""
        plates = self._inj('PLATE_DEFAULTS')
        # every member of the Pw10 stem starts ticked
        self.assertLessEqual(set(self.stem), set(plates))
        # no primary plate starts ticked
        self.assertTrue(all(p.endswith(('WT', 'MLN', 'KO')) for p in plates), plates)

    def test_js_ticks_listed_validation_plates(self):
        """The Plates init ticks exactly the listed plates, so a listed validation plate starts ticked;
        with no list, every plate except the validation plates starts ticked (as before)."""
        # the init rule that lets plate_defaults tick a validation plate
        self.assertIn('ticked[p] = plateDefaults ? plateDefaults.indexOf(p) !== -1 : !isValidationPlate(p);', self.html)

    def test_activity_defaults_from_config(self):
        """ACTIVITY_DEFAULTS ['Single', 'Low'] -> only the matching Activity levels start ticked."""
        # the bare names resolve to the real level labels
        self.assertEqual(sorted(self._inj('ACTIVITY_DEFAULTS')), ['Low (2-10)', 'Single (1)'])

    def test_no_level_box_from_config(self):
        """ACTIVITY_NO_LEVEL false -> __ACTIVITY_NO_LEVEL__ false, so the Compound tab "no level" box starts
        unticked and the rows of its hits are hidden on load."""
        # the injected start state of the no-level box
        self.assertIn('window.__ACTIVITY_NO_LEVEL__ = false;\n', self.js)

    def test_empty_target_defaults_tick_all(self):
        """Empty DEPMAP/CONF/LOF_DEFAULTS -> null, so every box starts ticked. An injected [] is truthy
        in JS and would untick every box, which hides all genes."""
        for name in ('DEPMAP_DEFAULTS', 'CONF_DEFAULTS', 'LOF_DEFAULTS'):
            # null = all boxes ticked
            self.assertIsNone(self._inj(name), name)

    def test_labels_toggle_off_from_config(self):
        """LABELS_ON false -> __LABELS_DEFAULT_ON__ = false, and the JS starts hideOtherLabels and the eye
        icon from it: only FBXO31-dependent (+ pinned) genes keep labels on load; a click still flips it."""
        # the config value reaches the page
        self.assertIn('window.__LABELS_DEFAULT_ON__ = false;', self.js)
        # the label rule starts from it
        self.assertIn('var hideOtherLabels = (window.__LABELS_DEFAULT_ON__ === false);', self.html)
        # the eye icon starts from it
        self.assertIn('tg.classList.toggle("off", hideOtherLabels);   // icon follows labels_default_on', self.html)

    def test_z_fit_off_from_config(self):
        """Z_FIT_PAD null -> __RANGES__.zFitPad null, so fitZ does nothing and Plotly fits the z axis to
        all genes (the invisible backdrop), as before the fit."""
        # null reaches the page
        self.assertIsNone(self._inj('RANGES')['zFitPad'])
        # fitZ stops on null
        self.assertIn('if (R.zFitPad == null) return false;', self.html)


class TestMemoryFreeing(unittest.TestCase):
    """FREE_UPSTREAM frees the combined measure/mscore/report inside get_iface (measure right after
    `meas` is built, mscore/report after their derivations) so the ~65M-row frame doesn't linger
    through the render — which still works because it only needs `meas`. EXPORT_COMBINED dumps the
    three tables to parquet first, so the export survives even though the frames are freed."""

    @classmethod
    def setUpClass(cls):
        make_synthetic.main('tmp')
        params = px.PARAMS(_CFG).load_params()
        params.FREE_UPSTREAM = True
        params.EXPORT_COMBINED = True
        params.PX_PARQUET_DIR = 'tmp/px_parquet'
        data = px.DATA()
        for m in ('load_chemical_lib_df', 'load_old_df', 'load_new_df',
                  'get_contaminants_and_controls', 'get_gene_research'):
            getattr(data, m)(params)
        out = px.OUTPUT()
        out.combine_datasets(data, params)
        out.get_de_validated(data, params)
        out.get_iface(data, params)
        out.build_interface(data, params, 'tmp/out_free')
        cls.out = out

    def test_combined_frames_freed(self):
        # measure/mscore/report are released inside get_iface once their derivations finished
        self.assertIsNone(self.out.measure)
        self.assertIsNone(self.out.mscore)
        self.assertIsNone(self.out.report)

    def test_render_inputs_survive(self):
        # the frames the interface actually needs are intact despite the freeing
        self.assertIsNotNone(self.out.meas)
        self.assertGreater(len(self.out.compounds_df), 0)

    def test_export_combined_written(self):
        # EXPORT_COMBINED wrote the three parquet dumps before the frames were freed
        for f in ['Px_MEASURE.parquet', 'Px_MSCORE.parquet', 'Px_REPORT.parquet']:
            self.assertTrue(os.path.exists(os.path.join('tmp/px_parquet', f)), f'{f} not exported')

    def test_html_written_after_free(self):
        # the full render still completes end-to-end with the frames freed
        self.assertTrue(os.path.exists('tmp/out_free/interfaces/Serac_Px_interface.html'))


class TestResolveNJobs(unittest.TestCase):
    """The NJOBS config knob resolves to a concrete worker count for the volcano render:
    <=0/None -> auto (all CPUs but 2); a positive int -> exactly that many."""

    def test_resolve_n_jobs(self):
        import os
        auto = max(1, (os.cpu_count() or 8) - 2)
        # 0 / None / negative -> auto (leave 2 cores free)
        for v in (0, None, -1):
            self.assertEqual(px.resolve_n_jobs(v), auto)
        # a positive int (incl. numeric string from YAML) -> that exact count
        self.assertEqual(px.resolve_n_jobs(4), 4)
        self.assertEqual(px.resolve_n_jobs('8'), 8)
        # never returns < 1
        self.assertGreaterEqual(px.resolve_n_jobs(0), 1)


class TestResolvePlateDefaults(unittest.TestCase):
    """SHOW_PLATE (config/--show_plate) picks which Plates-filter blocks open default-ticked:
    empty/None -> the single latest date; a list of YYYYMMDD dates -> exactly those dates'
    plates, with YYYYMMDD normalised to the YYYY-MM-DD form plate2date stores;
    'validation YYYYMMDD' -> the stems of that validation block (a date never ticks them)."""

    def setUp(self):
        self.p2d = {'Pa': '2026-08-11', 'Pb': '2026-08-12', 'Pc': '2026-08-12', 'Pd': '2026-08-13'}

    def test_default_latest_only(self):
        # no SHOW_PLATE -> only the latest date's plates ticked
        plates, dates = px.resolve_plate_defaults(self.p2d, None)
        self.assertEqual(plates, ['Pd'])
        self.assertEqual(dates, ['2026-08-13'])

    def test_multiple_yyyymmdd_dates(self):
        # a list of YYYYMMDD dates -> every plate on any of them, dates normalised to YYYY-MM-DD
        plates, dates = px.resolve_plate_defaults(self.p2d, ['20260812', '20260813'])
        self.assertEqual(plates, ['Pb', 'Pc', 'Pd'])
        self.assertEqual(dates, ['2026-08-12', '2026-08-13'])

    def test_ints_and_blanks_tolerated(self):
        # YAML ints and stray blank/empty entries are coerced/dropped, not errors
        plates, _ = px.resolve_plate_defaults(self.p2d, [20260811, '', ' '])
        self.assertEqual(plates, ['Pa'])

    def test_validation_block_ticks_whole_stem(self):
        """'validation 20260812' with suffixes (WT, KO) -> both plates of stem Pv (first dated 08-12,
        KO re-run 08-13), and no primary plate or other stem. This is the block the filter shows."""
        p2d = {**self.p2d, 'PvWT': '2026-08-12', 'PvKO': '2026-08-13', 'PwWT': '2026-08-13'}
        plates, blocks = px.resolve_plate_defaults(p2d, ['validation 20260812'], ('WT', 'KO'))
        # the whole Pv stem, nothing else
        self.assertEqual(plates, ['PvKO', 'PvWT'])
        # the label is the Plates-filter block head
        self.assertEqual(blocks, ['validation 2026-08-12'])

    def test_date_skips_validation_plates(self):
        """'20260813' with suffixes (WT, KO) -> only the primary plate Pd. PvKO and PwWT have that date,
        but they sit in validation blocks, so a date entry does not tick them."""
        p2d = {**self.p2d, 'PvWT': '2026-08-12', 'PvKO': '2026-08-13', 'PwWT': '2026-08-13'}
        plates, _ = px.resolve_plate_defaults(p2d, ['20260813'], ('WT', 'KO'))
        # the date block only
        self.assertEqual(plates, ['Pd'])

    def test_validation_ticks_all_validation_plates(self):
        """'validation' with no date (2026-11-04: the filter shows one validation block) -> every validation
        plate of every stem and date, and no primary plate; with a date entry too, that date's plates join.
        'validation20260812' (no space) is the same as 'validation 20260812'."""
        p2d = {**self.p2d, 'PvWT': '2026-08-12', 'PvKO': '2026-08-13', 'PwWT': '2026-08-13'}
        plates, blocks = px.resolve_plate_defaults(p2d, ['validation'], ('WT', 'KO'))
        # all validation plates, nothing else
        self.assertEqual(plates, ['PvKO', 'PvWT', 'PwWT'])
        # the entry label
        self.assertEqual(blocks, ['validation'])
        # a date entry adds its primary plates
        self.assertEqual(px.resolve_plate_defaults(p2d, ['Validation', 20260813], ('WT', 'KO'))[0],
                         ['Pd', 'PvKO', 'PvWT', 'PwWT'])
        # no space after 'validation' still names the dated stems
        self.assertEqual(px.resolve_plate_defaults(p2d, ['validation20260812'], ('WT', 'KO'))[0], ['PvKO', 'PvWT'])

    def test_undated_plates(self):
        """Input: `plates` adds plates with no date: the primary plate Pn, PvMLN of the dated stem Pv, and the stem Pu
        (PuWT, PuKO) with no dated plate. Expected: a date entry never ticks them; 'validation' ticks every validation
        plate; 'validation 20260812' ticks PvMLN with its stem, not Pu. Rationale: PX_KEEP_UNDATED (user decision
        2026-12-09); the same plates as the page link (linkPlates)."""
        p2d, suf = {**self.p2d, 'PvWT': '2026-08-12', 'PvKO': '2026-08-13'}, ('WT', 'MLN', 'KO')
        extra = ['Pn', 'PvMLN', 'PuWT', 'PuKO', 'Pa']
        # a date entry: the dated primary plates of that date only
        self.assertEqual(px.resolve_plate_defaults(p2d, ['20260811'], suf, extra)[0], ['Pa'])
        # 'validation': every validation plate, with or without a date
        self.assertEqual(px.resolve_plate_defaults(p2d, ['validation'], suf, extra)[0],
                         ['PuKO', 'PuWT', 'PvKO', 'PvMLN', 'PvWT'])
        # 'validation 20260812': the whole Pv stem, also its plate with no date
        self.assertEqual(px.resolve_plate_defaults(p2d, ['validation 20260812'], suf, extra)[0], ['PvKO', 'PvMLN', 'PvWT'])
        # no entry: the latest date block, as before
        self.assertEqual(px.resolve_plate_defaults(p2d, None, suf, extra)[0], ['Pd'])


class TestDownloadCddPngs(unittest.TestCase):
    """data.download_cdd_pngs: opt-in download of the missing library PNGs from CDD Vault.
    - UPDATE_PNGS false -> no-op (no import, no network).
    - UPDATE_PNGS true  -> reads the token file, asks CDD by name (/molecules?names=, 100 a call)
      for the library compounds without a PNG, and drives the CDD downloader with the library's
      naming convention (prefix 'SRB-', strip_prefix False) into SRB_PNG_DIR.
    The real CDD module and its session are stubbed via sys.modules, so no network call is made."""

    def test_noop_when_disabled(self):
        """UPDATE_PNGS false returns immediately and never touches the downloader."""
        import types
        from types import SimpleNamespace
        boom = types.ModuleType('download_cdd_structures')
        def _explode(*a, **k):
            raise AssertionError('CDD downloader called though UPDATE_PNGS is false')
        boom.make_session = boom.download_all = _explode
        sys.modules['download_cdd_structures'] = boom
        try:
            # disabled -> returns None without importing/calling the downloader
            self.assertIsNone(px.DATA().download_cdd_pngs(SimpleNamespace(UPDATE_PNGS=False)))
        finally:
            del sys.modules['download_cdd_structures']

    def test_asks_cdd_by_name_for_missing_pngs(self):
        """Library of 152 fake names plus an empty one; the first already has a PNG; CDD lacks the last.
        Expect: token read+stripped; the 151 missing names go to /vaults/7108/molecules in 2 calls
        (100 + 51); a returned molecule whose name was not asked (a synonym hit) is dropped; and
        download_all gets the 150 found molecules with prefix 'SRB-' / strip_prefix False into SRB_PNG_DIR."""
        import types, tempfile
        from types import SimpleNamespace
        calls = {'get': []}
        lib = [f'C_{i:04d}' for i in range(152)]

        class _Resp:
            def __init__(self, objs): self.objs = objs
            def raise_for_status(self): pass
            def json(self): return {'count': len(self.objs), 'objects': self.objs}

        class _Session:
            def get(self, url, params=None, timeout=None):
                asked = params['names'].split(',')
                calls['get'].append((url, asked))
                return _Resp([{'id': lib.index(n), 'name': n} for n in asked if n != lib[-1]]
                             + [{'id': -1, 'name': 'SYNONYM_HIT'}])

        m = types.ModuleType('download_cdd_structures')
        m.API_BASE = 'https://cdd.test/api/v1'
        def _mk(tok): calls['token'] = tok; return _Session()
        def _dl(s, v, mols, out, **kw): calls['dl'] = {'vault': v, 'mols': mols, 'out': str(out), **kw}; return (len(mols), 0, 0)
        m.make_session, m.download_all = _mk, _dl
        sys.modules['download_cdd_structures'] = m
        with tempfile.TemporaryDirectory() as d:
            tok = os.path.join(d, 'tok')
            with open(tok, 'w') as _f: _f.write('SECRET\n')
            png_dir = os.path.join(d, 'srb_png')
            os.makedirs(png_dir)
            open(os.path.join(png_dir, f'{lib[0]}.png'), 'wb').close()
            data = px.DATA()
            data.serac_df = pd.DataFrame({'compound': lib + [None]})
            params = SimpleNamespace(UPDATE_PNGS=True, CDD_VAULT=7108, CDD_TOKEN_FILE=tok, SRB_PNG_DIR=png_dir)
            try:
                data.download_cdd_pngs(params)
            finally:
                del sys.modules['download_cdd_structures']
        # token read from the file and stripped before make_session
        self.assertEqual(calls['token'], 'SECRET')
        # the missing names go to the vault molecules route in 2 calls of 100 and 51
        self.assertEqual([u for u, _ in calls['get']], ['https://cdd.test/api/v1/vaults/7108/molecules'] * 2)
        self.assertEqual([len(n) for _, n in calls['get']], [100, 51])
        # the name with a PNG on disk is not asked
        self.assertNotIn(lib[0], [x for _, n in calls['get'] for x in n])
        # download_all gets only the asked names that CDD found (no synonym hit, no name that CDD lacks)
        self.assertEqual([x['name'] for x in calls['dl']['mols']], lib[1:-1])
        # library filename convention + configured output dir + vault
        self.assertEqual(calls['dl']['prefix'], 'SRB-')
        self.assertFalse(calls['dl']['strip_prefix'])
        self.assertEqual(calls['dl']['out'], png_dir)
        self.assertEqual(calls['dl']['vault'], 7108)


class TestVolcanoDedup(unittest.TestCase):
    """Volcano render dedup: the base (grey cloud + significant points + axes) is rendered
    ONCE per experiment and the focal-gene ring/label is overlaid cheaply per gene, so many
    (gene, experiment) cells share one matplotlib render. Uses synthetic data (no fixture)."""

    @classmethod
    def setUpClass(cls):
        import numpy as np
        import xml.etree.ElementTree as ET
        cls.ET = ET
        from python import functions as F
        cls.F = F
        rng = np.random.RandomState(0)
        n = 300
        lf = rng.normal(0, 2.5, n)
        pv = 10.0 ** (-np.abs(rng.normal(0, 2.2, n)))
        sig = ((np.abs(lf) >= 1.0) & (pv <= 0.05)).astype(int)
        df = pd.DataFrame({'compound': 'UC1', 'genes': [f'G_{i:03d}' for i in range(n)],
                           'logfc': lf, 'pvalue': pv, 'significant': sig})
        df.loc[0, ['logfc', 'pvalue', 'significant']] = [4.0, 1e-6, 1]   # known focal position
        cls.df, cls.n_sig, cls.genes = df, int(sig.sum()), set(df['genes'])
        cls.base, cls.geom = F._volcano_base_svg(df, 'UC1', key='compound',
                                                 sig_col='significant', xmin=-8, xmax=8, size_px=350)

    def test_base_valid_and_titled(self):
        """The base SVG is valid XML, is a fixed 252pt square (no tight-bbox crop), and carries
        exactly one <title> gene-name tooltip per significant point (no ring baked in)."""
        root = self.ET.fromstring(self.base)   # parses as XML
        # fixed geometry -> exactly size_px*0.72 square, aspect 1
        self.assertAlmostEqual(self.geom['W'], 252.0, places=1)
        self.assertAlmostEqual(self.geom['H'], 252.0, places=1)
        # one gene-name <title> per significant point
        titles = [t.text for t in root.iter() if t.tag.endswith('title') and t.text in self.genes]
        self.assertEqual(len(titles), self.n_sig)
        # the base has no focal ring (that is overlaid per gene)
        self.assertNotIn('<g id="tgt-ring">', self.base)

    def test_ring_position_analytic(self):
        """_apply_ring places the focal ring at the analytically-expected image fraction and
        returns matching (fx, fy, aspect) for the cross-plate trace line."""
        g = self.geom
        self.assertEqual(g['xy']['G_000'], (4.0, 6.0))   # -log10(1e-6) = 6
        svg, fx, fy, asp = self.F._apply_ring(self.base, g, 'G_000', return_pos=True)
        exp_fx = g['L'] + (4.0 - g['xmin']) / (g['xmax'] - g['xmin']) * (g['R'] - g['L'])
        exp_fy = 1 - (g['B'] + (6.0 - g['ymin']) / (g['ymax'] - g['ymin']) * (g['T'] - g['B']))
        # returned fraction matches the closed-form axis->image mapping
        self.assertAlmostEqual(fx, exp_fx, places=3)
        self.assertAlmostEqual(fy, exp_fy, places=3)
        # square image -> aspect 1
        self.assertEqual(asp, 1.0)
        # the drawn ring circle sits at (fx*W, fy*H)
        circ = [e for e in self.ET.fromstring(svg).iter() if e.tag.endswith('circle')]
        self.assertTrue(circ)
        self.assertAlmostEqual(float(circ[0].get('cx')), fx * g['W'], places=1)
        self.assertAlmostEqual(float(circ[0].get('cy')), fy * g['H'], places=1)

    def test_base_shared_across_focal_genes(self):
        """Two focal genes reuse the identical base body — only the tgt-ring overlay differs.
        This is the dedup invariant: the expensive render is not repeated per gene."""
        a = self.F._apply_ring(self.base, self.geom, 'G_000')
        b = self.F._apply_ring(self.base, self.geom, 'G_001')

        def strip(s):
            i = s.rfind('<g id="tgt-ring">')
            return s if i == -1 else s[:i] + s[s.rfind('</svg>'):]
        # everything except the ring overlay is byte-identical
        self.assertEqual(strip(a), strip(b))
        # each carries its own focal label
        self.assertIn('>G_000<', a)
        self.assertIn('>G_001<', b)

    def test_absent_focal_gene_no_ring(self):
        """A focal gene with no data in the experiment yields the base unchanged (no ring)."""
        svg = self.F._apply_ring(self.base, self.geom, 'NOT_A_GENE')
        # no ring overlay is injected when the gene is absent
        self.assertNotIn('<g id="tgt-ring">', svg)


class TestBuildOldDf(unittest.TestCase):
    """DATA.build_old_df (DFRAW_OVERWRITE=true) rebuilds df_raw + MS from the three old proteomics exports.
    fn.load_proteomics_data is mocked with synthetic frames, so no real file is read."""

    def test_build_old_df(self):
        """Input: 3 mocked exports (2, 3 and 4 rows); the third has the short Vault column names. Expected:
        df_raw has 9 rows in export order; MS has [compound, ndown, origin, activity, date], one row per export,
        and the third compound comes from its batch ID; exports 2 and 3 use mode='cddvault'. Rationale: this is
        the recipe that made the current DFRAW_PATH and MS_PATH files (MS_ML notebook MS_cytotox)."""
        import tempfile
        from unittest import mock
        from types import SimpleNamespace
        nd, act = 'MSData - Proteomics activities: Nr. Down', 'MSData - Proteomics activities: Cmpd Activity'
        def raw(n, c): return pd.DataFrame({'genes': [f'G_{i:03d}' for i in range(n)], 'logfc': -1.0, 'compound': c})
        rets = [(raw(2, 'SRB-0000001'), pd.DataFrame({'Molecule Name': ['SRB-0000001'], nd: [5], act: ['Single']})),
                (raw(3, 'SRB-0000002'), pd.DataFrame({'Molecule Name': ['SRB-0000002'], nd: [7], act: ['Low']})),
                (raw(4, 'SRB-0000003'), pd.DataFrame({'Molecule-Batch ID': ['SRB-0000003-002'], 'Nr. Down': [9],
                                                      'Cmpd Activity': ['Medium']}))]
        with tempfile.TemporaryDirectory() as d:
            p = SimpleNamespace(RAW_PROTEOMICS_PATH='r', CLEAN_PROTEOMICS_PATH='c', PX_20260520_DB='db20',
                                PX_20260520_CDDVAULT='v20', PX_20260529_DB='db29', PX_20260529_CDDVAULT='v29',
                                DFRAW_PATH=os.path.join(d, 'df_raw.parquet'), MS_PATH=os.path.join(d, 'MS.parquet'),
                                dbx=lambda path: path)    # the 'local' backend: paths pass as they are
            with mock.patch.object(px.fn, 'load_proteomics_data', side_effect=rets) as lpd:
                px.DATA().build_old_df(p)
            df_raw, MS = pd.read_parquet(p.DFRAW_PATH), pd.read_parquet(p.MS_PATH)
        # df_raw = the three exports, in export order
        self.assertEqual(df_raw['compound'].tolist(), ['SRB-0000001'] * 2 + ['SRB-0000002'] * 3 + ['SRB-0000003'] * 4)
        # MS has the schema of the current MS_PATH file
        self.assertEqual(MS.columns.tolist(), ['compound', 'ndown', 'origin', 'activity', 'date'])
        # one MS row per export; the third compound comes from its batch ID
        self.assertEqual(MS['compound'].tolist(), ['SRB-0000001', 'SRB-0000002', 'SRB-0000003'])
        self.assertEqual(MS['ndown'].tolist(), [5, 7, 9])
        self.assertEqual(MS['activity'].tolist(), ['Single', 'Low', 'Medium'])
        # the origin names the export, and the date comes from the origin
        self.assertEqual(MS['origin'].tolist(), ['MS20260429', 'MS20260520', 'MS20260529'])
        self.assertEqual(MS['date'].dt.strftime('%Y-%m-%d').tolist(), ['2026-04-29', '2026-05-20', '2026-05-29'])
        # each export reads its own two files
        self.assertEqual([c.args for c in lpd.call_args_list], [('r', 'c'), ('db20', 'v20'), ('db29', 'v29')])
        # the first export uses the default mode; the two Vault exports use mode='cddvault'
        self.assertEqual([c.kwargs.get('mode') for c in lpd.call_args_list], [None, 'cddvault', 'cddvault'])

    def test_load_old_df_rebuilds_only_when_asked(self):
        """Input: DFRAW_OVERWRITE false, then true, with build_old_df mocked. Expected: no rebuild, then one
        rebuild; both runs load the files. Rationale: a normal build must never rewrite DFRAW_PATH."""
        import tempfile
        from unittest import mock
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            p = SimpleNamespace(DFRAW_PATH=os.path.join(d, 'df_raw.parquet'), MS_PATH=os.path.join(d, 'MS.parquet'))
            pd.DataFrame({'genes': ['G_001', 'G_002'], 'MSPlate': ['P1', 'P1'], 'logfc': [-1.0, 0.5],
                          'pvalue': [0.01, 0.5], 'significant': [1, 0]}).to_parquet(p.DFRAW_PATH)
            pd.DataFrame({'compound': ['SRB-0000001'], 'ndown': [5]}).to_parquet(p.MS_PATH)
            for flag, n_calls in ((False, 0), (True, 1)):
                p.DFRAW_OVERWRITE = flag
                data = px.DATA()
                with mock.patch.object(px.DATA, 'build_old_df') as build:
                    data.load_old_df(p)
                # build_old_df runs only when DFRAW_OVERWRITE is true
                self.assertEqual(build.call_count, n_calls, f'DFRAW_OVERWRITE={flag}')
                # the files are loaded in both cases
                self.assertEqual((len(data.df_raw), len(data.MS)), (2, 1))

    def test_load_old_df_stops_on_p0(self):
        """Input: a df_raw file with p = 0 on a significant-down row (a file written before the exact parse).
        Expected: ValueError that names DFRAW_OVERWRITE. Rationale: the score -log10(p) * -logfc is infinite there,
        and the clip at 100 that hid it is gone (2026-10-26)."""
        import tempfile
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            p = SimpleNamespace(DFRAW_PATH=os.path.join(d, 'df_raw.parquet'), MS_PATH=os.path.join(d, 'MS.parquet'),
                                DFRAW_OVERWRITE=False)
            pd.DataFrame({'genes': ['G_001'], 'MSPlate': ['P1'], 'logfc': [-1.0], 'pvalue': [0.0],
                          'significant': [1]}).to_parquet(p.DFRAW_PATH)
            pd.DataFrame({'compound': ['SRB-0000001'], 'ndown': [5]}).to_parquet(p.MS_PATH)
            # the load stops and names the rebuild flag
            with self.assertRaisesRegex(ValueError, 'DFRAW_OVERWRITE'):
                px.DATA().load_old_df(p)


class TestGeneMsScore(unittest.TestCase):
    """gene_ms_score (user decision 2026-10-26): the dot's z is the validation score of a validation target, else
    the highest FBX score, else the highest legacy (April-May) score of a significant-down row, else 0. Raw scale."""

    MS = pd.DataFrame({'genes': ['G1', 'G2', 'G2', 'G3', 'G3', 'G4'],
                       'source': ['FBX', 'FBX', 'df_raw', 'df_raw', 'df_raw', 'df_raw'],
                       'logfc': [None, None, -2.0, -1.0, 1.5, 0.8],
                       'ms_score': [120.0, 30.0, 90.0, 40.0, -7.0, -3.0]}).astype({'genes': 'category', 'source': 'category'})

    def test_rule(self):
        """Input: G1 a validation target (50) with FBX 120; G2 FBX 30 and legacy 90; G3 legacy only (a down row 40
        and an up row); G4 a significant-up legacy row only; G5 a target with no mscore row. Expected: G1 50
        validation, G2 30 FBX, G3 40 April-May, G4 0 with no source, G5 20 validation. Rationale: an FBX score wins
        over a higher legacy score (BCL6), and the legacy score fills only the genes with no FBX score."""
        z = px.gene_ms_score(self.MS, pd.Series({'G1': 50.0, 'G5': 20.0})).set_index('genes')
        # the score of each gene
        self.assertEqual(z['ms_score'].to_dict(), {'G1': 50.0, 'G2': 30.0, 'G3': 40.0, 'G4': 0.0, 'G5': 20.0})
        # the source of each score
        self.assertEqual(z['ms_source'].to_dict(),
                         {'G1': 'validation', 'G2': 'FBX', 'G3': 'April-May', 'G4': '', 'G5': 'validation'})

    def test_row_without_gene_dropped(self):
        """Input: the rows of MS plus an FBX row with no gene (pandas reads the symbol 'NA' as missing). Expected: no
        gene dot without a name. Rationale: a NaN gene went into __AREA_DATA__, and JSON.parse stopped the page script
        (no dots, no target filters; found 2026-10-26)."""
        ms = pd.concat([self.MS, pd.DataFrame({'genes': [None], 'source': ['FBX'], 'logfc': [None], 'ms_score': [50.0]})],
                       ignore_index=True).astype({'genes': 'category', 'source': 'category'})
        z = px.gene_ms_score(ms, None)
        # every dot has a gene name, and the four named genes stay
        self.assertFalse(z['genes'].isna().any())
        self.assertEqual(sorted(z['genes']), ['G1', 'G2', 'G3', 'G4'])

    def test_no_validation_score(self):
        """Input: no validation scores (None). Expected: G1 takes its FBX score. Rationale: a build without
        validation data keeps working."""
        z = px.gene_ms_score(self.MS, None).set_index('genes')
        # the FBX score, from the FBX source
        self.assertEqual((z.loc['G1', 'ms_score'], z.loc['G1', 'ms_source']), (120.0, 'FBX'))


class TestGeneAssociation(unittest.TestCase):
    """gene_association (user decision 2026-10-26): with the RDS opentarget table, a validation target's
    px_ms_score_glues association first, else the opentarget value; without it, the max OT_CACHE overall_score."""

    OT = pd.DataFrame({'target_symbol': ['G1', 'G1', 'G2'], 'overall_score': [0.2, 0.7, 0.4]})

    def test_ot_cache(self):
        """Input: no opentarget table (None). Expected: each gene's highest OT_CACHE overall_score. Rationale: config
        ASSOC_SOURCE 'ot_cache' keeps the y of the builds before 2026-10-26."""
        a = px.gene_association(self.OT, pd.Series({'G1': 0.9}), None)
        # the OT_CACHE max, the validation value is not used
        self.assertEqual(a.to_dict(), {'G1': 0.7, 'G2': 0.4})

    def test_opentarget(self):
        """Input: validation values G1 0.9, G3 empty, G4 0.3 (G4 not in opentarget); opentarget G1 0.5, G2 0.6, G3 0.1.
        Expected: G1 0.9, G2 0.6, G3 0.1, G4 0.3. Rationale: px_ms_score_glues > opentarget; an empty validation
        value falls back to opentarget; a target that opentarget lacks (HSPB11 in the real data) keeps its value."""
        a = px.gene_association(self.OT, pd.Series({'G1': 0.9, 'G3': float('nan'), 'G4': 0.3}),
                                pd.Series({'G1': 0.5, 'G2': 0.6, 'G3': 0.1}))
        # the validation value first, else opentarget
        self.assertEqual(a.to_dict(), {'G1': 0.9, 'G2': 0.6, 'G3': 0.1, 'G4': 0.3})


class TestValidationExperimentScores(unittest.TestCase):
    """validation_experiment_scores (user decision 2026-10-26): the MS slider filters each experiment, and a
    validation target's own validation experiments use its validation score."""

    def test_rule(self):
        """Input: G1 (validation score 50) as a hit on its own validation contrast, a tested-target row, a stem
        completion and a hit on a primary reference plate; G2 a hit on a contrast that names only G1; G3 named but
        with no validation score. Expected: 50 for the G1 hit and the G1 target row, NaN for all others. Rationale:
        the validation sets use the validation score, the primary screen plates their own score."""
        import numpy as np
        cdf = pd.DataFrame({'gene': ['G1', 'G1', 'G1', 'G1', 'G2', 'G3'],
                            'uniquecontrast': ['u1', 'u2', 'u3', 'u4', 'u1', 'u5'],
                            'plate': ['P1WT', 'P1KO', 'P2KO', 'Pw50', 'P1WT', 'P3WT'],
                            'is_completion': [False, True, True, False, False, False],
                            'is_target': [False, True, False, False, False, False]})
        rep = pd.DataFrame({'uniquecontrast': ['u1', 'u2', 'u3', 'u4', 'u5'], 'target': ['G1', 'G1', 'G1;G9', 'G1', 'G3']})
        s = px.validation_experiment_scores(cdf, rep, pd.Series({'G1': 50.0}), ['P1WT', 'P1KO', 'P2KO', 'P3WT'])
        # the validation score only on the G1 hit and the G1 tested-target row of its validation plates
        np.testing.assert_array_equal(s.to_numpy(), [50.0, 50.0, np.nan, np.nan, np.nan, np.nan])


class TestResolveOutputDir(unittest.TestCase):
    """--output_dir: a local path is the build dir; the config PUBLISH_DEV_URL builds in PUBLISH_STAGE_DIR
    and then publishes to the dev site; the production URL and any other URL stop the CLI before the build."""

    def test_resolve_output_dir(self):
        """Input: a local path, the PUBLISH_DEV_URL with and without its last slash, the production URL,
        another URL. Expected: (path, False), (stage dir, True) twice, then SystemExit twice. Rationale: a typo
        in the URL must not start a long build, and production gets a build only through --promote."""
        from types import SimpleNamespace
        p = SimpleNamespace(PUBLISH_URL='https://host.example/Px_interface/', PUBLISH_STAGE_DIR='stage',
                            PUBLISH_DEV_URL='https://host.example/dev/Px_interface/')
        # a local path is the build dir, with no publish
        self.assertEqual(px.resolve_output_dir('tmp/out', p), ('tmp/out', False))
        # the PUBLISH_DEV_URL, with or without its last slash -> the stage dir, and a publish
        self.assertEqual(px.resolve_output_dir('https://host.example/dev/Px_interface/', p), ('stage', True))
        self.assertEqual(px.resolve_output_dir('https://host.example/dev/Px_interface', p), ('stage', True))
        # the production URL and another URL stop the CLI
        for url in ('https://host.example/Px_interface/', 'https://other.example/'):
            with self.assertRaises(SystemExit, msg=url):
                px.resolve_output_dir(url, p)


class TestPublish(unittest.TestCase):
    """aws_publish_targets + publish_interface with mocked AWS clients (no network): the bucket name
    comes from the account, the EC2 from its Name tag; the S3 push skips the build-only files and shows
    errors only; the EC2 copies the HTML last."""

    def _params(self):
        from types import SimpleNamespace
        return SimpleNamespace(PUBLISH_PROJECT='proj', PUBLISH_REGION='eu-north-1', PUBLISH_S3_PREFIX='interfaces/',
                               PUBLISH_WEBROOT='/var/www/webapp/Px_interface/',
                               PUBLISH_URL='https://host.example/Px_interface/',
                               PUBLISH_DEV_S3_PREFIX='dev/interfaces/',
                               PUBLISH_DEV_WEBROOT='/var/www/webapp/dev/Px_interface/',
                               PUBLISH_DEV_URL='https://host.example/dev/Px_interface/',
                               PUBLISH_EXCLUDE=['*_2dtest.html', 'volcanoes_px/*.json'])

    def _session(self, n_instances=1, ping='Online', status='Success'):
        from unittest import mock
        c = {name: mock.MagicMock() for name in ('sts', 's3', 'ec2', 'ssm')}
        c['sts'].get_caller_identity.return_value = {'Account': '123456789012'}
        c['ec2'].describe_instances.return_value = {
            'Reservations': [{'Instances': [{'InstanceId': f'i-{k}'} for k in range(n_instances)]}]}
        c['ssm'].describe_instance_information.return_value = {'InstanceInformationList': [{'PingStatus': ping}]}
        c['ssm'].send_command.return_value = {'Command': {'CommandId': 'c-1'}}
        c['ssm'].get_command_invocation.return_value = {
            'Status': status, 'StandardOutputContent': 'files=3\n', 'StandardErrorContent': 'error text'}
        session = mock.MagicMock()
        session.client.side_effect = lambda name: c[name]
        return session, c

    def _publish(self, status, promote=False, dry_out=''):
        """Run publish_interface on a temp interfaces/ folder; return (the aws CLI argv of each call, SSM command
        lines, dir). `dry_out` is the stdout of each aws call (the promote dry run reads it). self.aws and
        self.ssm keep the mocks, for a test that expects a SystemExit."""
        import tempfile
        from unittest import mock
        session, c = self._session(status=status)
        self.ssm = c['ssm']
        with tempfile.TemporaryDirectory() as d:
            for f in ('Serac_Px_interface.html', 'Serac_Px_interface_data.js', 'Serac_Px_interface_2dtest.html',
                      'volcanoes_px/a.svg', 'volcanoes_px/positions.json'):
                os.makedirs(os.path.dirname(os.path.join(d, 'interfaces', f)), exist_ok=True)
                with open(os.path.join(d, 'interfaces', f), 'w') as fh:
                    fh.write('x')
            with mock.patch.object(px.subprocess, 'run', return_value=mock.Mock(returncode=0, stdout=dry_out)) as self.aws, \
                 mock.patch.object(px.time, 'sleep'):
                px.publish_interface(d, self._params(), (session, 'b', 'i-0'), promote=promote)
        return ([k.args[0] for k in self.aws.call_args_list],
                c['ssm'].send_command.call_args.kwargs['Parameters']['commands'], d)

    def test_targets(self):
        """Input: one running EC2, SSM Online. Expected: bucket proj-interface-<account> and that EC2.
        Rationale: git holds neither ID, so the CLI must find both at run time."""
        from unittest import mock
        session, c = self._session()
        with mock.patch.object(px.boto3, 'Session', return_value=session):
            _, bucket, iid = px.aws_publish_targets(self._params())
        # bucket = <project>-interface-<account>, and the one running <project>-instance
        self.assertEqual((bucket, iid), ('proj-interface-123456789012', 'i-0'))
        # the EC2 lookup filters on the Name tag
        self.assertIn({'Name': 'tag:Name', 'Values': ['proj-instance']},
                      c['ec2'].describe_instances.call_args.kwargs['Filters'])

    def test_targets_stop(self):
        """Input: no EC2, two EC2s, or an SSM agent that is not Online. Expected: SystemExit each time.
        Rationale: stop before the long build, not after it."""
        from unittest import mock
        for kw in ({'n_instances': 0}, {'n_instances': 2}, {'ping': 'ConnectionLost'}):
            session, _ = self._session(**kw)
            with mock.patch.object(px.boto3, 'Session', return_value=session):
                # each bad target stops the CLI
                with self.assertRaises(SystemExit, msg=str(kw)):
                    px.aws_publish_targets(self._params())

    def test_publish_interface(self):
        """Input: an interfaces/ folder with 2 build-only files. Expected: one S3 push, to the dev prefix, that
        excludes them and shows errors only; the EC2 stops at the first error, stops if nginx does not ask for
        the password at the dev path, copies all but the HTML, then the HTML, then sets the nginx owner.
        Rationale: a publish never goes to production, no page loads before its data, and no file name shows."""
        calls, lines, d = self._publish('Success')
        # one aws call: the S3 push interfaces/ -> s3://b/dev/interfaces/, errors only
        self.assertEqual(len(calls), 1)
        cmd = calls[0]
        self.assertEqual(cmd[:5], ['aws', 's3', 'sync', os.path.join(d, 'interfaces'), 's3://b/dev/interfaces/'])
        self.assertIn('--only-show-errors', cmd)
        # both build-only patterns are excluded
        self.assertEqual([cmd[i + 1] for i, a in enumerate(cmd) if a == '--exclude'],
                         ['*_2dtest.html', 'volcanoes_px/*.json'])
        # the EC2 stops at the first error
        self.assertEqual(lines[0], 'set -e')
        # the EC2 copies nothing if the dev path answers without the password (not 401, not a 302 to a login page)
        self.assertIn("-w '%{http_code} %{redirect_url}' https://127.0.0.1/dev/Px_interface/)\" in "
                      "401*|302*/login?next=*) ;; *) echo", lines[1])
        # the first copy skips the HTML, and the second copy (no exclude) brings it last
        self.assertIn("--exclude '*.html'", lines[2])
        self.assertTrue(lines[3].startswith('aws s3 sync s3://b/dev/interfaces/ /var/www/webapp/dev/Px_interface/'))
        self.assertNotIn('--exclude', lines[3])
        # both EC2 copies compare exact dates: a new HTML of the same size must not be skipped
        self.assertTrue(all('--exact-timestamps' in l for l in lines[2:4]))
        # nginx owns the copied files
        self.assertEqual(lines[4], 'chown -R root:nginx /var/www/webapp/dev/Px_interface/')

    def test_promote(self):
        """Input: promote=True, and a dry run against the dev site that lists no file. Expected: the dry run
        (dev prefix, same excludes), then the S3 push to the production prefix, then the EC2 copy into the
        production folder after the password check at the production path. Rationale: production gets the
        build that the dev site shows, with no rebuild."""
        calls, lines, d = self._publish('Success', promote=True)
        # first the dry run against the dev prefix, with the same excludes
        self.assertEqual(calls[0][:5], ['aws', 's3', 'sync', os.path.join(d, 'interfaces'), 's3://b/dev/interfaces/'])
        self.assertIn('--dryrun', calls[0])
        self.assertEqual([calls[0][i + 1] for i, a in enumerate(calls[0]) if a == '--exclude'],
                         ['*_2dtest.html', 'volcanoes_px/*.json'])
        # then the push to the production prefix (no dry run)
        self.assertEqual(calls[1][:5], ['aws', 's3', 'sync', os.path.join(d, 'interfaces'), 's3://b/interfaces/'])
        self.assertNotIn('--dryrun', calls[1])
        # the EC2 checks the password at the production path, then copies into the production folder
        self.assertIn('https://127.0.0.1/Px_interface/)', lines[1])
        self.assertTrue(lines[3].startswith('aws s3 sync s3://b/interfaces/ /var/www/webapp/Px_interface/'))

    def test_promote_refuses_changed_build(self):
        """Input: promote=True, and a dry run that lists 2 files (a build after the dev publish). Expected:
        SystemExit after the dry run, with no S3 push and no EC2 command. Rationale: production must get only
        the build that the user checked on the dev site."""
        # the promote stops
        with self.assertRaises(SystemExit):
            self._publish('Success', promote=True, dry_out='(dryrun) upload: a to s3://b/x\n(dryrun) upload: c to s3://b/y\n')
        # the dry run was the only aws call
        self.assertEqual(self.aws.call_count, 1)
        # the EC2 got no command
        self.assertFalse(self.ssm.send_command.called)

    def test_publish_interface_ec2_failure(self):
        """Input: the SSM command ends Failed. Expected: SystemExit. Rationale: a failed EC2 copy must
        not look like a success."""
        # a failed EC2 sync stops the CLI with an error
        with self.assertRaises(SystemExit):
            self._publish('Failed')


class TestLogin(unittest.TestCase):
    """aws-vpn/px_login.py, the cookie login of both sites (2026-12-09), on a free local port. A fake nginx password
    check (px_login.CHECK) accepts only user:pw. Also the boot template that installs it (aws-vpn/user_data.sh.tftpl)."""
    SITES = (('', '/Px_interface/', 'px=', '/'), ('/dev', '/dev/Px_interface/', 'px_dev=', '/dev/'))   # prefix, home, cookie, path

    @classmethod
    def setUpClass(cls):
        import base64, http.server, importlib.util, tempfile, threading
        spec = importlib.util.spec_from_file_location('px_login', os.path.join(_REPO_ROOT, 'aws-vpn', 'px_login.py'))
        cls.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)
        good = 'Basic ' + base64.b64encode(b'user:pw').decode()

        class Check(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.headers.get('Authorization') == good else 401)
                self.end_headers()

            def log_message(self, *a):
                pass
        cls.check = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Check)
        cls.check_url, cls.m.CHECK = cls.m.CHECK, f'http://127.0.0.1:{cls.check.server_address[1]}/check'
        with tempfile.NamedTemporaryFile('w', suffix='.token', delete=False) as f:
            f.write('k' * 64 + '\n')
        cls.token_file = f.name
        cls.srv = cls.m.serve(0, cls.token_file)
        cls.m.Login.log_message = lambda *a: None
        for s in (cls.check, cls.srv):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        for s in (cls.check, cls.srv):
            s.shutdown()
            s.server_close()
        os.unlink(cls.token_file)

    def _req(self, path, form=None):
        """(status, headers, body) of a GET of `path`, or of a POST of the dict `form`; no redirect is followed."""
        import urllib.error, urllib.parse, urllib.request

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        try:
            r = urllib.request.build_opener(NoRedirect).open(
                self.base + path, data=urllib.parse.urlencode(form).encode() if form else None, timeout=5)
        except urllib.error.HTTPError as e:
            r = e
        return r.getcode(), r.headers, r.read().decode()

    def test_sign_in_form(self):
        """Input: GET /login and /dev/login with next=<a page of the site with a query>. Expected: 200 and a form that
        1Password detects: method post to the same page, the two fields each with a label, an id, a name and the
        autocomplete value, a submit button; `next` HTML-escaped in a hidden field; the title of the site; the photo
        and the logo from /login/. Rationale: the 1Password developer guide; the form is the reason for this login."""
        for prefix, home, _, _ in self.SITES:
            code, _, body = self._req(f'{prefix}/login?next={home}?a=1&b="2"')
            # the form page answers 200
            self.assertEqual(code, 200)
            # one post form to the page, its two fields with a label, an id, a name and an autocomplete value, a submit
            for s in (f'<form id="login" method="post" action="{prefix}/login">', '<label for="username">',
                      'id="username" name="username" autocomplete="username"', '<label for="password">',
                      'type="password" id="password" name="password" autocomplete="current-password"',
                      '<button type="submit"'):
                self.assertIn(s, body)
            # the title of the site, the photo and the logo
            for s in (f'<h1>Serac Px interface{" (dev)" if prefix else ""}</h1>', 'url(/login/cover.jpg)',
                      'src="/login/logo.jpg"'):
                self.assertIn(s, body)
            # the hidden next keeps the full page address, HTML-escaped
            self.assertIn(f'name="next" value="{home}?a=1&amp;b=&quot;2&quot;"', body)

    def test_sign_in(self):
        """Input: POST /login and /dev/login with a wrong, then with the right password (the fake check accepts
        user:pw). Expected: wrong -> 401, the form again with the error, no cookie; right -> 303 to `next` with its
        #fragment, and the cookie of the site (the key, the path of the site, Max-Age of HOURS, Secure, HttpOnly,
        SameSite=Lax). Rationale: nginx lets a request in only with this cookie, and a deep link survives the sign-in."""
        for prefix, home, name, path in self.SITES:
            nxt = f'{home}#Tab=Compound'
            code, h, body = self._req(f'{prefix}/login', {'username': 'user', 'password': 'bad', 'next': nxt})
            # a wrong password: 401, the error text, no cookie
            self.assertEqual((code, 'Wrong username or password.' in body, h.get('Set-Cookie')), (401, True, None))
            code, h, _ = self._req(f'{prefix}/login', {'username': 'user', 'password': 'pw', 'next': nxt})
            # the right password: 303 back to the page, with its fragment
            self.assertEqual((code, h['Location']), (303, nxt))
            # the cookie of the site holds the session key, only over HTTPS, hidden from scripts
            self.assertEqual(h['Set-Cookie'], f'{name}{"k" * 64}; Path={path}; Max-Age={int(self.m.HOURS * 3600)}; '
                                              'Secure; HttpOnly; SameSite=Lax')

    def test_next_stays_on_the_site(self):
        """Input: next values that leave the site, go to the other site or break a header, and one page of the site,
        for both sites. Expected: the home page of the site for the bad ones, the page unchanged. Rationale: no
        redirect to another site, no split header."""
        for (prefix, home, _, _), (_, other, _, _) in zip(self.SITES, self.SITES[::-1]):
            for bad in ('https://evil.example/', f'//evil.example{home}', other, '', f'{home}\r\nSet-Cookie: x=1'):
                # a value outside the site becomes the home page of the site
                self.assertEqual(self.m.safe_next(prefix, bad), home, msg=repr(bad))
            # a page of the site stays as it is
            self.assertEqual(self.m.safe_next(prefix, f'{home}a.html#Plate=x,y'), f'{home}a.html#Plate=x,y')

    def test_sign_out(self):
        """Input: GET /logout and /dev/logout. Expected: 303 to the login page of the site and an empty cookie of the
        site with Max-Age=0. Rationale: the browser drops the session (Basic Auth has no sign-out)."""
        for prefix, _, name, path in self.SITES:
            code, h, _ = self._req(f'{prefix}/logout')
            # back to the form, and the browser drops the cookie of the site
            self.assertEqual((code, h['Location'], h['Set-Cookie']),
                             (303, f'{prefix}/login', f'{name}; Path={path}; Max-Age=0; Secure; HttpOnly; SameSite=Lax'))

    def test_user_data(self):
        """Input: aws-vpn/user_data.sh.tftpl rendered as Terraform's templatefile renders it (the values of ec2.tf;
        px_login_py = base64gzip of px_login.py). Expected: only those values in ${...}, bash -n passes, the embedded
        service is px_login.py byte for byte, nginx has the maps, the cookie checks of both sites, the login location
        (the 4 pages of px-login, not the photo) and the password check on the ports and the cookie names of
        px_login.py, the photo and the logo come from S3 login/ to the /login/ location, and the user data stays
        below 16 KB. Rationale: a bad template stops the server at boot (both sites), and Terraform renders it only
        at apply."""
        import base64, gzip, re, subprocess, urllib.parse
        d = os.path.join(_REPO_ROOT, 'aws-vpn')
        with open(os.path.join(d, 'px_login.py'), 'rb') as f:
            py = f.read()
        with open(os.path.join(d, 'user_data.sh.tftpl')) as f:
            tpl = f.read()
        val = {'region': 'eu-north-1', 'project': 'proj', 'bucket': 'proj-interface-1', 'login_hours': '12',
               'px_login_py': base64.b64encode(gzip.compress(py)).decode()}
        # the template uses only the values that ec2.tf passes
        self.assertEqual(set(re.findall(r'\$\{(\w+)\}', tpl)), set(val))
        out = re.sub(r'\$\{(\w+)\}', lambda x: val[x.group(1)], tpl)
        # bash accepts the rendered script
        self.assertEqual(subprocess.run(['bash', '-n'], input=out, text=True).returncode, 0)
        blob = re.search(r"echo '([A-Za-z0-9+/=]+)' \| base64 -d \| gunzip > /opt/px-login/px_login.py", out).group(1)
        # the embedded login service is px_login.py, byte for byte
        self.assertEqual(gzip.decompress(base64.b64decode(blob)), py)
        nginx = out.split("<<'NGINX'\n")[1].split('\nNGINX\n')[0]
        # the map bucket for the 64-character key (default 64: nginx -t fails, seen on the EC2 2026-12-09), the proxy
        # to px-login, the localhost password check and the location of the photo and the logo
        for s in ('map_hash_bucket_size 128;', 'include /etc/px-login/token.map;', 'location ~ ^(/dev)?/log(in|out)$ {',
                  f'proxy_pass http://127.0.0.1:{self.m.PORT};', f'listen {urllib.parse.urlsplit(self.check_url).netloc};',
                  f'location = {urllib.parse.urlsplit(self.check_url).path} {{', 'empty_gif;', 'location /login/ {'):
            self.assertIn(s, nginx)
        for prefix, (_, home, name) in self.m.SITES.items():
            # each site: the map of its cookie, and the cookie check on its pages that sends to its login page
            for s in (f'map $cookie_{name} ${name}_ok {{', f'location {home} {{\n        auth_basic off;\n        if '
                      f'(${name}_ok = 0) {{\n            return 302 {prefix}/login?next=$request_uri;'):
                self.assertIn(s, nginx)
        login = re.search(r'location ~ (\S+) \{', nginx).group(1)
        # the login location takes the 4 pages of px-login, and not the photo, the logo or a page of a site
        self.assertEqual([p for p in ('/login', '/logout', '/dev/login', '/dev/logout', '/login/cover.jpg',
                                      '/dev/Px_interface/', '/Px_interface/login') if re.search(login, p)],
                         ['/login', '/logout', '/dev/login', '/dev/logout'])
        # the page takes its photo and logo from /login/, and the boot pass copies them there from S3 login/
        self.assertEqual(set(re.findall(r'/login/\w+\.jpg', self.m.PAGE.template)), {'/login/cover.jpg', '/login/logo.jpg'})
        self.assertIn('aws s3 sync "s3://$BUCKET/login/" /var/www/webapp/login/ ', out)
        # the boot pass writes the session key where px_login.py reads it
        self.assertIn(f'> {self.m.TOKEN_FILE} ||', out)
        # the user data stays below the EC2 limit of 16 KB
        self.assertLess(len(out.encode()), 16384)


class TestDropboxAccess(unittest.TestCase):
    """Dropbox readers (fn.dbx_target / dbx_open / dbx_glob / dbx_push, bound by PARAMS.setup_dropbox). The
    cluster has no Dropbox client: with DROPBOX_BACKEND 'rclone', a path under DROPBOX_LOCAL_ROOT goes to the
    rclone remote, as in MS_ML; every other path, and every path with 'local', stays on the local disk.
    subprocess.run is mocked, so no test calls rclone or the network."""

    ROOT = '/mnt/c/Users/gtamo/Serac Biosciences Dropbox/'

    def _params(self, d, backend=None):
        """PARAMS from a temp config that has the DROPBOX_* keys only when `backend` is given."""
        import yaml
        cfg = {} if backend is None else {'DROPBOX_BACKEND': backend, 'DROPBOX_REMOTE': 'dropbox:',
                                          'DROPBOX_LOCAL_ROOT': self.ROOT}
        with open(os.path.join(d, 'config.yaml'), 'w') as fh:
            yaml.safe_dump(cfg, fh)
        return px.PARAMS(os.path.join(d, 'config.yaml')).load_params()

    def test_target(self):
        """Input: a laptop Dropbox path (with '//'), a path outside the root, and prefix None. Expected:
        'dropbox:Serac_team/x/y.csv', then None two times. Rationale: the config keeps the laptop paths, and
        the cluster maps them to the remote as MS_ML does."""
        # a path under the root maps to the remote; '//' counts as one '/'
        self.assertEqual(px.fn.dbx_target(self.ROOT + 'Serac_team/x//y.csv', 'dropbox:', self.ROOT),
                         'dropbox:Serac_team/x/y.csv')
        # a path outside the root is local
        self.assertIsNone(px.fn.dbx_target('/home/gtamo/MS_ML/data/x.csv', 'dropbox:', self.ROOT))
        # backend 'local' (prefix None): every path is local
        self.assertIsNone(px.fn.dbx_target(self.ROOT + 'Serac_team/x.csv', 'dropbox:', None))

    def test_local_backend(self):
        """Input: a config with no DROPBOX_* keys, and a temp folder. Expected: dbx_push writes a csv (parent
        folders made); dbx returns the path; '*.csv' lists files only and '*/' folders only; no rclone call.
        Rationale: the laptop and the test fixtures read the disk, as before."""
        import tempfile
        from unittest import mock
        df = pd.DataFrame({'a': [1, 2], 'b': ['x', 'y']})
        with tempfile.TemporaryDirectory() as d, mock.patch('subprocess.run') as run:
            p = self._params(d)
            f = os.path.join(d, 'sub', 'f.csv')
            p.dbx_push(df, f)
            opened, back = p.dbx(f), pd.read_csv(p.dbx(f))
            files, dirs = p.dbx_glob(os.path.join(d, 'sub'), '*.csv'), p.dbx_glob(d, '*/')
        # a local path comes back as it is
        self.assertEqual(opened, f)
        # the pushed csv reads back the same (no index column)
        pd.testing.assert_frame_equal(back, df)
        # '*.csv' lists files only; '*/' lists folders only (config.yaml is a file)
        self.assertEqual((files, dirs), ([f], [os.path.join(d, 'sub')]))
        # the local backend never calls rclone
        run.assert_not_called()

    def test_rclone_backend(self):
        """Input: DROPBOX_BACKEND rclone, mocked rclone output. Expected: `rclone cat` on the mapped path gives
        a buffer pandas reads; `rclone lsf` names come back in the config form, and '[0-9]*/' keeps the date
        folders only; dbx_push sends the csv bytes to `rclone rcat`; a local path makes no rclone call.
        Rationale: the cluster reads the laptop's config paths from Dropbox directly."""
        import tempfile
        from unittest import mock
        out = {'cat': b'a,b\n1,x\n', 'lsf': b'20260601/\n20260616_02/\nnotes.txt\nold/\n', 'rcat': b''}
        fake = lambda cmd, input=None, capture_output=True: mock.Mock(returncode=0, stdout=out[cmd[1]], stderr=b'')
        root = self.ROOT + 'Serac_team/Data_Prototype'
        with tempfile.TemporaryDirectory() as d, mock.patch('subprocess.run', side_effect=fake) as run:
            p = self._params(d, 'rclone')
            df = pd.read_csv(p.dbx(root + '/20260601/x_FBX_REPORT.csv'))
            tranches = p.dbx_glob(root, '[0-9]*/')
            p.dbx_push(df, self.ROOT + 'Serac_team/out/df.csv')
            n_rclone, local = run.call_count, p.dbx(os.path.join(d, 'config.yaml'))
        cmds = [c.args[0] for c in run.call_args_list]
        # the Dropbox path streams with rclone cat from the mapped remote path
        self.assertEqual(cmds[0], ['rclone', 'cat', 'dropbox:Serac_team/Data_Prototype/20260601/x_FBX_REPORT.csv'])
        # pandas reads the streamed bytes
        self.assertEqual(df.to_dict('list'), {'a': [1], 'b': ['x']})
        # rclone lsf lists the mapped folder; only the date folders match, in the config path form
        self.assertEqual(cmds[1], ['rclone', 'lsf', 'dropbox:Serac_team/Data_Prototype'])
        self.assertEqual(tranches, [root + '/20260601', root + '/20260616_02'])
        # dbx_push uploads the csv bytes (no index) with rclone rcat
        self.assertEqual((cmds[2], run.call_args_list[2].kwargs['input']),
                         (['rclone', 'rcat', 'dropbox:Serac_team/out/df.csv'], b'a,b\n1,x\n'))
        # a local path comes back as it is, with no rclone call, also with the rclone backend
        self.assertEqual((local, run.call_count), (os.path.join(d, 'config.yaml'), n_rclone))

    def test_rclone_error_raises(self):
        """Input: rclone exits 1 with a message. Expected: OSError with that message. Rationale: a missing
        folder or an expired token must stop the build with rclone's reason, not give an empty table."""
        from unittest import mock
        fail = mock.Mock(returncode=1, stdout=b'', stderr=b'directory not found')
        with mock.patch('subprocess.run', return_value=fail):
            # the rclone message reaches the error
            with self.assertRaisesRegex(OSError, 'directory not found'):
                px.fn.dbx_glob(self.ROOT + 'Serac_team/missing', '*', 'dropbox:', self.ROOT)

    def test_tranche_folders_listed_once(self):
        """Input: the synthetic fixture, with params.dbx_glob wrapped to count its calls. Expected: one call
        for FBX_DIR plus one per date folder; TRANCHE_CSVS holds every tranche. Rationale: one rclone listing
        takes ~1 s, so load_new_df must not list a folder again for each file kind."""
        from unittest import mock
        params, _, _ = _pipeline()
        spy, data = mock.Mock(side_effect=params.dbx_glob), px.DATA()
        with mock.patch.object(params, 'dbx_glob', spy):
            data.load_new_df(params)
        n_dirs = sum(os.path.isdir(os.path.join(params.FBX_DIR, n)) for n in os.listdir(params.FBX_DIR))
        # one listing of FBX_DIR + one per date folder (this fixture has no VALIDATION_DIR)
        self.assertEqual(spy.call_count, 1 + n_dirs)
        # every tranche keeps its csv list
        self.assertEqual(sorted(data.TRANCHE_CSVS), sorted(data.FBX_TRANCHES))

    def test_pipeline_through_rclone(self):
        """Input: the synthetic fixture read through the 'rclone' backend: FBX_DIR and the PX_* exports sit
        under DROPBOX_LOCAL_ROOT, and a fake rclone serves the fixture files. Expected: the same FBX tables,
        REPORT and plate dates as the local build. Rationale: every Dropbox file arrives as a stream that
        pandas can read one time only, and CLEAN_PROTEOMICS_PATH (outside the root) stays local in that run."""
        from pathlib import Path
        from unittest import mock
        root = os.path.abspath('tmp') + '/'

        def fake(cmd, input=None, capture_output=True):   # rclone cat / lsf, served from the fixture
            local = os.path.join(root, cmd[2][len('fake:'):])
            if cmd[1] == 'cat':
                return mock.Mock(returncode=0, stdout=Path(local).read_bytes(), stderr=b'')
            names = [n + ('/' if os.path.isdir(os.path.join(local, n)) else '') for n in os.listdir(local)]
            return mock.Mock(returncode=0, stdout='\n'.join(names).encode(), stderr=b'')

        def build(params):
            data, out = px.DATA(), px.OUTPUT()
            for m in ('load_chemical_lib_df', 'load_old_df', 'load_new_df', 'get_contaminants_and_controls'):
                getattr(data, m)(params)
            out.combine_datasets(data, params)
            return data, out

        _pipeline()                                       # the fixture exists
        data_l, out_l = build(px.PARAMS(_CFG).load_params())
        p = px.PARAMS(_CFG).load_params()
        for k in ('FBX_DIR', 'PX_20260520_DB', 'PX_20260520_CDDVAULT', 'PX_20260529_DB', 'PX_20260529_CDDVAULT'):
            setattr(p, k, os.path.abspath(getattr(p, k)))
        p.DROPBOX_BACKEND, p.DROPBOX_REMOTE, p.DROPBOX_LOCAL_ROOT = 'rclone', 'fake:', root
        p.setup_dropbox()
        with mock.patch('subprocess.run', side_effect=fake) as run:
            data_r, out_r = build(p)
        n_rclone = run.call_count
        # the Dropbox reads really went through rclone
        self.assertGreater(n_rclone, 0)
        # the same tranches, by folder name
        self.assertEqual([os.path.basename(t) for t in data_r.FBX_TRANCHES], [os.path.basename(t) for t in data_l.FBX_TRANCHES])
        # the same FBX tables
        for k in ('FBX_MEASURE', 'FBX_MSSCORE', 'FBX_REPORT'):
            pd.testing.assert_frame_equal(getattr(data_r, k), getattr(data_l, k), obj=k)
        # the same REPORT (the source exports read through rclone) and the same plate dates
        pd.testing.assert_frame_equal(out_r.report, out_l.report)
        self.assertEqual(out_r.plate2date, out_l.plate2date)


class TestRdsTable(unittest.TestCase):
    """fn.rds_table: a read-only session with a verified certificate, COPY of the quoted table, credentials
    split at the first ':'. psycopg2.connect is mocked, so no database is needed."""

    def test_rds_table(self):
        """Input: a credential file 'user:pa:ss' and a fake cursor that writes a 2-row CSV. Expected: the frame of
        that CSV; connect gets user 'user', password 'pa:ss' and sslmode verify-full; the session is read-only;
        the COPY quotes the table name. Rationale: a password may hold ':', and the build never writes to the DB."""
        import tempfile
        from unittest import mock
        conn = mock.MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.copy_expert.side_effect = lambda q, buf: buf.write(b'id,plate\n1,Pw1\n2,Pw2\n')
        with tempfile.TemporaryDirectory() as d:
            cred = os.path.join(d, 'cred')
            with open(cred, 'w') as fh:
                fh.write('user:pa:ss\n')
            with mock.patch('psycopg2.connect', return_value=conn) as connect:
                df = px.fn.rds_table('px_fbx_report', 'host.example', 'postgres', cred, 'ca.pem')
        kw = connect.call_args.kwargs
        # the frame of the streamed CSV
        self.assertEqual(df.to_dict('list'), {'id': [1, 2], 'plate': ['Pw1', 'Pw2']})
        # the credentials split at the first ':', and the certificate is verified
        self.assertEqual((kw['user'], kw['password'], kw['sslmode']), ('user', 'pa:ss', 'verify-full'))
        # a read-only session, closed at the end
        conn.set_session.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        # the COPY names the table as a quoted identifier
        self.assertIn("Identifier('px_fbx_report')", repr(cur.copy_expert.call_args.args[0]))

    def test_rds_query(self):
        """Input: the SQL text 'SELECT target FROM px_ms_score_glues;' and a fake cursor that writes a 2-row CSV.
        Expected: the frame of that CSV; a read-only session, closed at the end; the COPY wraps the query without
        the ';'. Rationale: a notebook cell runs any read-only query, and 'COPY (...;)' is a syntax error."""
        import tempfile
        from unittest import mock
        conn = mock.MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.copy_expert.side_effect = lambda q, buf: buf.write(b'target\nG1\nG2\n')
        with tempfile.TemporaryDirectory() as d, mock.patch('psycopg2.connect', return_value=conn):
            open(os.path.join(d, 'cred'), 'w').write('u:p\n')
            df = px.fn.rds_query('SELECT target FROM px_ms_score_glues;', 'h', 'postgres', os.path.join(d, 'cred'), 'ca.pem')
        # the frame of the streamed CSV
        self.assertEqual(df.to_dict('list'), {'target': ['G1', 'G2']})
        # a read-only session, closed at the end
        conn.set_session.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        # the COPY holds the query text without the trailing ';'
        self.assertIn("SQL('SELECT target FROM px_ms_score_glues')", repr(cur.copy_expert.call_args.args[0]))


class TestExactPvalueParse(unittest.TestCase):
    """The exports and the database store p-values as plain decimals (no exponent). pandas' default float
    parser cuts a decimal after ~17 digits, so every p < ~1e-17 became 0 (found 2026-10-21: 599 RDS contrasts
    got an infinite ms score, and the volcanoes drew those points at the floor). The readers parse exactly."""

    P = '0.' + '0' * 30 + '5856726383653'          # 5.856726383653e-31 as a plain decimal

    def test_rds_table_exact(self):
        """Input: a fake COPY stream with one plain-decimal p of 5.9e-31. Expected: that exact value, not 0.
        Rationale: the MS score is -log10(p) * -logfc, so p = 0 gives an infinite score."""
        import tempfile
        from unittest import mock
        conn = mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value.copy_expert.side_effect = \
            lambda q, buf: buf.write(f'id,pvalue\n1,{self.P}\n'.encode())
        with tempfile.TemporaryDirectory() as d, mock.patch('psycopg2.connect', return_value=conn):
            open(os.path.join(d, 'cred'), 'w').write('u:p\n')
            p = px.fn.rds_table('px_fbx_measure', 'h', 'postgres', os.path.join(d, 'cred'), 'ca.pem')['pvalue'].iloc[0]
        # the exact value of the decimal
        self.assertEqual(p, float(self.P))

    def test_dropbox_tranche_exact(self):
        """Input: one tranche folder whose MEASURE holds a plain-decimal p of 5.9e-31. Expected: FBX_MEASURE keeps
        the exact value. Rationale: the Dropbox exports use the same format as the database."""
        import functools, tempfile
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            t = os.path.join(d, '20260101'); os.makedirs(t)
            uc = 'SRB.0000001.001_vs_DMSO'
            pd.DataFrame({'uniquecontrast': [uc], 'srbnumber': ['SRB-0000001-001'], 'plate': ['Pw1']}).to_csv(f'{t}/20260101_FBX_REPORT.csv', index=False)
            pd.DataFrame({'uniquecontrast': [uc], 'genes': ['G1'], 'plate': ['Pw1'], 'ms_score': [1.0]}).to_csv(f'{t}/20260101_FBX_MSSCORE.csv', index=False)
            open(f'{t}/20260101_FBX_MEASURE.csv', 'w').write(f'uniquecontrast,genes,pg,logfc,pvalue,significant,plate\n{uc},G1,P1,-2.0,{self.P},1,Pw1\n')
            data = px.DATA()
            data.load_dropbox_fbx(SimpleNamespace(FBX_DIR=d, dbx=lambda p: p, dbx_glob=functools.partial(px.fn.dbx_glob)))
        # the exact value of the decimal
        self.assertEqual(data.FBX_MEASURE['pvalue'].iloc[0], float(self.P))

    def test_legacy_export_exact(self):
        """Input: an old proteomics export (serac mode) whose raw table holds a plain-decimal p of 5.9e-31.
        Expected: df_raw keeps the exact value. Rationale: build_old_df makes df_raw from these exports, and the
        legacy MS score is -log10(p) * -logfc (found 2026-10-26: 522 legacy rows read p = 0)."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            open(f'{d}/raw.csv', 'w').write('MoleculeBatchID,MSPlate,genes,pg,logfc,pvalue,adjpval,significant,uniquecontrast\n'
                                            f'SRB-0000001-001,Plate1,G1,P1,-2.0,{self.P},{self.P},1,SRB.0000001.001_vs_DMSO\n')
            pd.DataFrame({'CDD Number': ['C1'], 'Molecule Name': ['SRB-0000001'],
                          'MSData - Proteomics activities: Source': ['SERAC'],
                          'MSData - Proteomics activities: Date': ['2026-04-29'],
                          'MSData - Proteomics activities: Molecule-Batch ID': ['SRB-0000001-001']}).to_csv(f'{d}/ms.csv', index=False)
            df_raw, _ = px.fn.load_proteomics_data(f'{d}/raw.csv', f'{d}/ms.csv', verbose=False)
        # the exact value of the decimal
        self.assertEqual(df_raw['pvalue'].iloc[0], float(self.P))


class TestRdsSource(unittest.TestCase):
    """PX_SOURCE 'rds' (2026-10-21): the FBX tables come from the Px database plus a local archive of what it
    lacks, and the plate dates come from PX_DATES. A fake database holds the tmp_vdir exports the way the
    platform loads them: every export appended in date order (ids increase), the FBX folders in the main
    tables, the validation folders in the glues tables (no plate column). It lacks the oldest FBX folder,
    holds one contrast with another adjpval (the database wins), one new contrast with no date, and one FBX
    contrast in the glues tables only (it keeps the score of its FBX export, like Pw108 in the real data)."""

    @classmethod
    def setUpClass(cls):
        import glob, tempfile
        from unittest import mock
        make_synthetic.main('tmp_vdir')
        cls.reexported = make_synthetic.add_validation_dir('tmp_vdir')
        cls.tmp = tempfile.TemporaryDirectory()
        params = px.PARAMS('tmp_vdir/config.yaml').load_params()
        params.IFACE_DIR = os.path.join(cls.tmp.name, 'iface_dropbox')
        params.RDS_HOST = params.RDS_DATABASE = params.RDS_CRED_FILE = params.RDS_CA_BUNDLE = 'fake'
        params.PX_DATES = os.path.join(cls.tmp.name, 'PX_dates.csv')
        params.PX_ARCHIVE_DIR = os.path.join(cls.tmp.name, 'px_archive')
        cls.ref = cls._build(params)

        # the fake database: exports in date order (validation after FBX on a tie), FBX -> main, validation -> glues
        folders = sorted(glob.glob('tmp_vdir/fbx/*') + glob.glob('tmp_vdir/validation/*'),
                         key=lambda d: (os.path.basename(d), 'validation' in d))
        tables, n = {t: [] for t in ('px_fbx_measure', 'px_fbx_report', 'px_fbx_glues', 'px_fbx_glues_report')}, 0
        for d in folders:
            if os.path.basename(d) == '20260601':
                continue                                  # the database lacks the oldest FBX folder
            val = 'validation' in d
            for kind, table in (('MEASURE', 'px_fbx_glues' if val else 'px_fbx_measure'),
                                ('REPORT', 'px_fbx_glues_report' if val else 'px_fbx_report')):
                df = pd.read_csv(glob.glob(os.path.join(d, f'*_{kind}.csv'))[0])
                tables[table].append(df.assign(id=range(n, n + len(df))))
                n += len(df)
        cls.db = {t: pd.concat(f, ignore_index=True) for t, f in tables.items()}
        cls.db['px_ms_score_glues'] = pd.read_csv(glob.glob('tmp_vdir/validation/*/*_MSSCORE.csv')[0])   # per-target scores
        # opentarget: one value per gene for the first 40 genes; G_00000 has another value than its validation one,
        # and G_00001 is absent (as HSPB11 in the real data)
        g = [x for x in make_synthetic.GENES[:40] if x != make_synthetic.GENES[1]]
        cls.db['opentarget'] = pd.DataFrame({'id': range(len(g)), 'approvedsymbol': g,
                                             'associationscore': [0.99] + [round(0.02 * i, 2) for i in range(1, len(g))]})
        m, r = cls.db['px_fbx_measure'], cls.db['px_fbx_report']
        cls.changed, base = r['uniquecontrast'].iloc[0], r['uniquecontrast'].iloc[1]
        m.loc[m['uniquecontrast'] == cls.changed, 'adjpval'] = 0.123
        cls.extra = base + '_NEW'
        cls.db['px_fbx_measure'] = pd.concat([m, m[m['uniquecontrast'] == base].assign(uniquecontrast=cls.extra, plate='Pw99')])
        cls.db['px_fbx_report'] = pd.concat([r, r[r['uniquecontrast'] == base].assign(uniquecontrast=cls.extra, plate='Pw99')])
        ms_ucs = set(cls.ref[0].FBX_MSSCORE['uniquecontrast'])
        cls.moved = next(uc for uc in r['uniquecontrast'] if uc in ms_ucs and uc not in (cls.changed, base))
        for src, dst in (('px_fbx_measure', 'px_fbx_glues'), ('px_fbx_report', 'px_fbx_glues_report')):
            t = cls.db[src]
            cls.db[dst] = pd.concat([cls.db[dst], t[t['uniquecontrast'] == cls.moved]], ignore_index=True)
            cls.db[src] = t[t['uniquecontrast'] != cls.moved]

        # archive + PX_DATES from the Dropbox build, then the same build from the fake database
        with mock.patch.object(px.fn, 'rds_table', side_effect=lambda table, **kw: cls.db[table].copy()):
            px.build_px_archive(params, cls.ref[1].plate2date)
            params.PX_SOURCE, params.IFACE_DIR = 'rds', os.path.join(cls.tmp.name, 'iface_rds')
            params.ASSOC_SOURCE = 'opentarget'
            cls.rds = cls._build(params)
            cls.cdd = cls._cdd_build(params)
        cls.params = params

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def _cdd_build(cls, params):
        """The RDS build with PX_DATES_FROM_CDD, up to combine_datasets. A fake CDD dates the new contrast (Pw99) and
        lists another day for a contrast that PX_DATES dates. Returns (data, output, the cdd_px_sources mock)."""
        import copy
        from unittest import mock
        p = copy.copy(params)
        p.PX_DATES_FROM_CDD, p.CDD_PX_PROTOCOL = True, 1
        r = cls.db['px_fbx_report'].drop_duplicates('uniquecontrast', keep='last').set_index('uniquecontrast')
        cdd = pd.DataFrame([(r.loc[cls.extra, 'srbnumber'], 'Pw99', 'SERAC', pd.Timestamp('2026-11-02')),
                            (r.loc[cls.changed, 'srbnumber'], r.loc[cls.changed, 'plate'], 'SERAC', pd.Timestamp('2020-01-01'))],
                           columns=['molecule_batch_identifier', 'plate', 'source', 'date'])
        data, out = px.DATA(), px.OUTPUT()
        with mock.patch.object(px.fn, 'cdd_px_sources', return_value=cdd) as call:
            for m in ('load_chemical_lib_df', 'load_old_df', 'load_new_df', 'get_contaminants_and_controls', 'get_gene_research'):
                getattr(data, m)(p)
            out.combine_datasets(data, p)
        return data, out, call

    @staticmethod
    def _build(params):
        """DATA -> combine -> get_iface; returns (data, output) with every frame kept."""
        data, out = px.DATA(), px.OUTPUT()
        for m in ('load_chemical_lib_df', 'load_old_df', 'load_new_df', 'get_contaminants_and_controls', 'get_gene_research'):
            getattr(data, m)(params)
        out.combine_datasets(data, params)
        out.get_de_validated(data, params)
        out.get_iface(data, params)
        return data, out

    def test_px_dates(self):
        """Input: the Dropbox build of the fixture. Expected: PX_DATES has one row per experiment of that build,
        every FBX experiment as FBX, each with its plate's date. Rationale: RDS has no date yet; this keeps them."""
        d = pd.read_csv(self.params.PX_DATES, dtype=str)
        # every FBX experiment of the build, as FBX
        self.assertEqual(set(d.loc[d['source'] == 'FBX', 'uniquecontrast']), set(self.ref[0].FBX_REPORT['uniquecontrast']))
        # one row per experiment
        self.assertFalse(d['uniquecontrast'].dropna().duplicated().any())
        # each experiment carries its plate's date of the build
        self.assertTrue((d['date'].fillna('') == d['plate'].map(self.ref[1].plate2date).fillna('')).all())

    def test_archive_holds_what_rds_lacks(self):
        """Input: a database without the 20260601 folder, and one FBX contrast in its glues tables only. Expected:
        the archive holds exactly that folder's experiments in measure, report and msscore, and the msscore archive
        also holds the glues-only contrast. Rationale: the data that RDS lacks stays available locally, and the
        formula scores the main table only."""
        import glob
        old = set(pd.read_csv(glob.glob('tmp_vdir/fbx/20260601/*_FBX_REPORT.csv')[0])['uniquecontrast'])
        for k in ('measure', 'report', 'msscore'):
            arc = pd.read_parquet(os.path.join(self.params.PX_ARCHIVE_DIR, f'fbx_{k}.parquet'))
            # the archived experiments = the experiments of the folder that the database lacks (+ the glues-only score)
            self.assertEqual(set(arc['uniquecontrast']), old | ({self.moved} if k == 'msscore' else set()), k)

    def test_glues_report_target_from_target_(self):
        """Input: the fake database with the genes of px_fbx_glues_report moved from `target` (now empty) to `target_`,
        as in the real table on 2026-12-01. Expected: FBX_REPORT has the same targets as the normal RDS build, and no
        `target_` column. Rationale: user decision 2026-12-01, the build reads target_ when target is empty."""
        from unittest import mock
        db = dict(self.db, px_fbx_glues_report=self.db['px_fbx_glues_report'].assign(target_=lambda d: d['target'], target=None))
        data = px.DATA()
        with mock.patch.object(px.fn, 'rds_table', side_effect=lambda table, **kw: db[table].copy()):
            data.load_rds_fbx(self.params)
        got, ref = (d.FBX_REPORT.set_index('uniquecontrast')['target'].sort_index() for d in (data, self.rds[0]))
        # the glues contrasts keep their targets
        self.assertGreater(ref.notna().sum(), 0)
        pd.testing.assert_series_equal(got, ref, check_dtype=False)
        # target_ does not reach the report
        self.assertNotIn('target_', data.FBX_REPORT.columns)

    def test_glues_report_colon_separator(self):
        """Input: the fake database with the genes of each px_fbx_glues_report target joined by ':' in place of ';', as
        one batch of the real table on 2026-12-01. Expected: FBX_REPORT has the targets of the normal RDS build (';').
        Rationale: the build splits a target at ';' only, so 'G1:G2' became one gene that no experiment measures, and
        its Compound tab row showed no volcano (user decision 2026-12-02: read ':' as ';')."""
        from unittest import mock
        g = self.db['px_fbx_glues_report']
        db = dict(self.db, px_fbx_glues_report=g.assign(target=g['target'].str.replace(';', ':')))
        data = px.DATA()
        with mock.patch.object(px.fn, 'rds_table', side_effect=lambda table, **kw: db[table].copy()):
            data.load_rds_fbx(self.params)
        got, ref = (d.FBX_REPORT.set_index('uniquecontrast')['target'].sort_index() for d in (data, self.rds[0]))
        # the fake table now joins two genes with ':'
        self.assertTrue(db['px_fbx_glues_report']['target'].str.contains(':', na=False).any())
        # the loader gives every target back with ';'
        pd.testing.assert_series_equal(got, ref, check_dtype=False)

    def test_glues_report_of_2026_12(self):
        """Input: the fake database with px_fbx_glues_report in the columns of the real table on 2026-12-01: the genes
        in `target_` (`target` empty) and the batch ids in `molecule_batch_id` (no `srbnumber`). Expected: the compounds
        of the glues contrasts, the panel rows and the Compound tab rows of the normal RDS build. Rationale: without
        `srbnumber` the validation experiments lost their compound, and the page showed no validation volcano."""
        import copy
        from unittest import mock
        g = self.db['px_fbx_glues_report']
        db = dict(self.db, px_fbx_glues_report=g.rename(columns={'srbnumber': 'molecule_batch_id'}).assign(target_=g['target'], target=None))
        p = copy.copy(self.params)
        p.IFACE_DIR = os.path.join(self.tmp.name, 'iface_rds_2026_12')
        with mock.patch.object(px.fn, 'rds_table', side_effect=lambda table, **kw: db[table].copy()):
            data, out = self._build(p)
        (ref_data, ref), ucs = self.rds, sorted(set(g['uniquecontrast']))
        # every glues contrast keeps its compound
        self.assertGreater(ref_data.uc2compound.reindex(ucs).notna().sum(), 0)
        pd.testing.assert_series_equal(data.uc2compound.reindex(ucs), ref_data.uc2compound.reindex(ucs))
        # the same panel rows, with the tested-target rows
        cols = ['gene', 'compound', 'plate', 'uniquecontrast', 'is_target']
        got, exp = (o.compounds_df[cols].astype(str).sort_values(cols).reset_index(drop=True) for o in (out, ref))
        self.assertTrue(exp['is_target'].eq('True').any())
        pd.testing.assert_frame_equal(got, exp)
        # the same Compound tab rows
        self.assertGreater(len(ref.compound_table), 0)
        pd.testing.assert_frame_equal(out.compound_table, ref.compound_table)

    def test_measure_and_report_reproduced(self):
        """Input: the same experiments from the database + the archive. Expected: FBX_MEASURE and FBX_REPORT equal
        the Dropbox build row for row, except the one contrast whose database copy differs. Rationale: first
        reproduce the last build (user decision 2026-10-21)."""
        cols = {'FBX_MEASURE': ['uniquecontrast', 'genes', 'pg', 'plate', 'logfc', 'pvalue', 'adjpval', 'significant'],
                'FBX_REPORT': ['uniquecontrast', 'srbnumber', 'plate', 'condition', 'activity', 'nr_down', 'target']}
        for k, c in cols.items():
            a, b = (getattr(x[0], k) for x in (self.ref, self.rds))
            a, b = (x.loc[x['uniquecontrast'] != self.changed, c].sort_values(c[:3]).reset_index(drop=True) for x in (a, b))
            # the same rows and values
            pd.testing.assert_frame_equal(a, b, check_dtype=False, obj=k)

    def test_validation_ms_score(self):
        """Input: px_ms_score_glues = the per-target MSSCORE of the validation folder. Expected: the RDS build has the
        same validation scores, and the two targets sit at the same z with the same source, as the Dropbox build.
        Rationale: both sources give one validation score per target (user decision 2026-10-26)."""
        # the same validation scores
        self.assertEqual(self.rds[0].VAL_MSSCORE.to_dict(), self.ref[0].VAL_MSSCORE.to_dict())
        # the targets sit at the same z, from the validation score
        a, b = (x[1].iface_df.set_index('gene').loc[['G_00000', 'G_00001'], ['ms_score', 'ms_source']] for x in (self.ref, self.rds))
        pd.testing.assert_frame_equal(a, b)

    def test_association_from_opentarget(self):
        """Input: ASSOC_SOURCE 'opentarget' (RDS build only); a fake opentarget table where G_00000 has 0.99 and
        G_00001 is absent; validation values 0.5 / 0.2. Expected: G_00000 0.5 and G_00001 0.2 (px_ms_score_glues
        first), every other gene its opentarget value or 0. Rationale: user decision 2026-10-26 (y = px_ms_score_glues
        > opentarget; the FBX MSSCORE exports hold the same opentarget values)."""
        import numpy as np
        y = self.rds[1].iface_df.set_index('gene')['association_score']
        # the two validation targets take their px_ms_score_glues value
        self.assertEqual(y[['G_00000', 'G_00001']].tolist(), [0.5, 0.2])
        # every other gene: the opentarget value, else 0
        rest = y.drop(['G_00000', 'G_00001'])
        ot = self.db['opentarget'].set_index('approvedsymbol')['associationscore']
        self.assertTrue(np.allclose(rest, ot.reindex(rest.index).fillna(0.0)))
        # the table gave values to the build
        self.assertGreater(int((rest > 0).sum()), 0)

    def test_database_wins(self):
        """Input: one contrast whose database adjpval (0.123) differs from its Dropbox export. Expected: the RDS
        build holds the database value. Rationale: user decision 2026-10-21 (RDS wins on a conflict)."""
        m = self.rds[0].FBX_MEASURE
        # every row of that contrast carries the database value
        self.assertTrue((m.loc[m['uniquecontrast'] == self.changed, 'adjpval'] == 0.123).all())

    def test_newest_insert_wins(self):
        """Input: a validation contrast uploaded two times (the later export has logfc 3.0). Expected: only the
        newer insert's 60 rows. Rationale: mirrors "newest tranche wins" (RDS holds 336 re-analysed contrasts)."""
        rows = self.rds[0].FBX_MEASURE[self.rds[0].FBX_MEASURE['uniquecontrast'] == self.reexported]
        # 60 gene rows, all from the newer upload
        self.assertEqual(len(rows), 60)
        self.assertTrue((rows['logfc'] == 3.0).all())

    def test_undated_experiment_skipped(self):
        """Input: a database experiment on a new plate that PX_DATES does not list. Expected: it is not in the FBX
        tables. Rationale: first reproduce the last build; a new experiment needs a date."""
        data = self.rds[0]
        # not in the report and not in the measure table
        self.assertNotIn(self.extra, set(data.FBX_REPORT['uniquecontrast']))
        self.assertNotIn(self.extra, set(data.FBX_MEASURE['uniquecontrast']))

    def test_cdd_dates_undated_experiment(self):
        """Input: PX_DATES_FROM_CDD true; a fake CDD that dates the new contrast (on the new plate Pw99) and lists
        another day for a contrast that PX_DATES dates. Expected: the new contrast enters the report and the measure
        table, with the formula MS score rows, and Pw99 takes the CDD day; the dated contrast and every plate of the
        RDS build keep their PX_DATES date. Rationale: user decision 2026-11-19 (the port of the MS_ML change)."""
        data, out, call = self.cdd
        # one CDD read, of the configured protocol
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0], 1)
        # CDD dated only the new contrast
        self.assertEqual(data.CDD_DATES, {self.extra: '2026-11-02'})
        # it is in the report and in the measure table
        self.assertIn(self.extra, set(data.FBX_REPORT['uniquecontrast']))
        self.assertIn(self.extra, set(data.FBX_MEASURE['uniquecontrast']))
        # its MS score rows are the formula rows of its significant, down-regulated measure rows
        meas = data.FBX_MEASURE[data.FBX_MEASURE['uniquecontrast'] == self.extra]
        self.assertEqual(int((data.FBX_MSSCORE['uniquecontrast'] == self.extra).sum()),
                         int(((meas['significant'] == 1) & (meas['logfc'] < 0)).sum()))
        # the new plate takes the CDD day, also on the combined report
        self.assertEqual(out.plate2date['Pw99'], '2026-11-02')
        self.assertTrue((out.report.loc[out.report['uniquecontrast'] == self.extra, 'date'] == pd.Timestamp('2026-11-02')).all())
        # every plate of the RDS build keeps its date
        self.assertEqual({p: out.plate2date.get(p) for p in self.rds[1].plate2date}, self.rds[1].plate2date)

    def test_keep_undated_experiments(self):
        """Input: PX_KEEP_UNDATED true (no CDD); the new contrast on the new plate Pw99, and a copy of it on a plate
        that PX_DATES dates. Expected: both enter the report and the measure table; the copy takes the date of its
        plate, Pw99 gets no date; every plate of the RDS build keeps its date. Rationale: user decision 2026-12-09
        (show the experiments that no source dates)."""
        import copy
        from unittest import mock
        p = copy.copy(self.params)
        p.PX_KEEP_UNDATED = True
        r = self.db['px_fbx_report']
        plate, dup = r.loc[r['uniquecontrast'] == self.changed, 'plate'].iloc[0], self.extra + '_DATED'
        db = dict(self.db)
        for t in ('px_fbx_measure', 'px_fbx_report'):
            db[t] = pd.concat([db[t], db[t][db[t]['uniquecontrast'] == self.extra].assign(uniquecontrast=dup, plate=plate)],
                              ignore_index=True)
        data, out = px.DATA(), px.OUTPUT()
        with mock.patch.object(px.fn, 'rds_table', side_effect=lambda table, **kw: db[table].copy()):
            for m in ('load_chemical_lib_df', 'load_old_df', 'load_new_df', 'get_contaminants_and_controls', 'get_gene_research'):
                getattr(data, m)(p)
            out.combine_datasets(data, p)
        # both new contrasts are in the report and in the measure table
        for uc in (self.extra, dup):
            self.assertIn(uc, set(data.FBX_REPORT['uniquecontrast']))
            self.assertIn(uc, set(data.FBX_MEASURE['uniquecontrast']))
        day = out.report.assign(uc=out.report['uniquecontrast'].astype(str)).set_index('uc')['date']
        # the copy takes the date of its plate
        self.assertEqual(day[dup], pd.Timestamp(out.plate2date[plate]))
        # Pw99 has no date, on the plate and on the combined report
        self.assertNotIn('Pw99', out.plate2date)
        self.assertTrue(pd.isna(day[self.extra]))
        # every plate of the RDS build keeps its date
        self.assertEqual({k: out.plate2date.get(k) for k in self.rds[1].plate2date}, self.rds[1].plate2date)

    def test_msscore(self):
        """Input: the RDS build. Expected: the main-table contrasts get ms_score = -log10(p) * -logfc on their
        significant, down-regulated rows; the archived contrasts keep their exported rows; the glues (validation)
        contrasts get no formula score. Rationale: the platform formula, and no score where the last build had none."""
        import numpy as np
        ms, meas = self.rds[0].FBX_MSSCORE, self.rds[0].FBX_MEASURE
        arc = pd.read_parquet(os.path.join(self.params.PX_ARCHIVE_DIR, 'fbx_msscore.parquet'))
        db_ms = ms[~ms['uniquecontrast'].isin(set(arc['uniquecontrast']))].merge(meas, on=['uniquecontrast', 'genes', 'pg'])
        # the formula, to float precision
        self.assertLess(float((db_ms['ms_score'] - -np.log10(db_ms['pvalue']) * -db_ms['logfc']).abs().max()), 1e-9)
        # one row per significant, down-regulated database row of the main table
        sig = meas[(meas['significant'] == 1) & (meas['logfc'] < 0) & meas['uniquecontrast'].isin(set(self.db['px_fbx_report']['uniquecontrast']))]
        self.assertEqual(len(db_ms), len(sig))
        # the archived contrasts keep their exported rows
        self.assertEqual(int(ms['uniquecontrast'].isin(set(arc['uniquecontrast'])).sum()), len(arc))
        # the only glues contrast with a score is the one with an archived export
        glues = set(self.db['px_fbx_glues']['uniquecontrast'])
        self.assertEqual(set(ms.loc[ms['uniquecontrast'].isin(glues), 'uniquecontrast']), {self.moved})

    def test_glues_contrast_keeps_exported_score(self):
        """Input: an FBX contrast that the database holds in the glues tables only (no formula score there), with
        rows in its FBX MSSCORE export. Expected: the RDS build gives it exactly the exported rows of the Dropbox
        build. Rationale: the Pw108 case of 2026-10-21; the archive fills the score that the database lacks."""
        import numpy as np
        key = ['genes', 'pg']
        a, b = (x[0].FBX_MSSCORE for x in (self.rds, self.ref))
        a, b = (x[x['uniquecontrast'] == self.moved].sort_values(key) for x in (a, b))
        # the same rows
        self.assertEqual(list(zip(a['genes'], a['pg'])), list(zip(b['genes'], b['pg'])))
        # the same scores
        np.testing.assert_allclose(a['ms_score'].to_numpy(), b['ms_score'].to_numpy())

    def test_dates_and_panels_reproduced(self):
        """Input: the RDS build. Expected: the same date for every plate of the report, and the same compound-panel
        rows (gene, compound, plate) as the Dropbox build. Rationale: the interface shows the same experiments."""
        ref_out, rds_out = self.ref[1], self.rds[1]
        plates = set(ref_out.report['plate'].astype(str))
        # the plate dates come back from PX_DATES unchanged
        self.assertEqual({p: rds_out.plate2date.get(p) for p in plates}, {p: ref_out.plate2date.get(p) for p in plates})
        # the same panel rows
        key = lambda o: set(zip(o.compounds_df['gene'], o.compounds_df['compound'], o.compounds_df['plate']))
        self.assertEqual(key(rds_out), key(ref_out))


class TestCddDates(unittest.TestCase):
    """fn.cdd_px_sources / cdd_pair_value / fbx_dates (2026-11-19, the same helpers as MS_ML): the CDD batch date of
    a database experiment that PX_DATES does not date. Synthetic ids only; the CDD helpers are faked."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.px_dates = os.path.join(self.tmp.name, 'PX_dates.csv')
        pd.DataFrame([dict(uniquecontrast='uc1', date='2026-06-16', source='FBX'),
                      dict(uniquecontrast='uc2', date=None, source='FBX'),
                      dict(uniquecontrast='uc9', date='2026-04-29', source='df_raw')]).to_csv(self.px_dates, index=False)
        self.cdd = pd.DataFrame([('SRB-0000001-001', 'Pw01', '2026-05-01'), ('SRB-0000002-001', 'Pw02', '2026-08-18'),
                                 ('SRB-0000003-001', 'Pw03', '2026-08-17'), ('SRB-0000003-001', 'Pw03', '2026-08-18')],
                                columns=['molecule_batch_identifier', 'plate', 'date'])
        self.cdd['date'] = pd.to_datetime(self.cdd['date'])

    def tearDown(self):
        self.tmp.cleanup()

    def test_px_dates_first_then_cdd(self):
        """Input: PX_DATES dates uc1 only (uc2 has an empty day, uc9 is not FBX); CDD lists uc2, two days for uc3 and
        nothing for uc4. Expected: uc1 keeps its PX_DATES day; uc2 and uc3 take the latest CDD day, uc3 through the
        Pw plate in its name; uc4 gets no day. Rationale: PX_DATES first, then CDD, as in MS_ML."""
        report = pd.DataFrame([('uc1', 'SRB-0000001-001', 'Pw01'), ('uc2', 'SRB-0000002-001', 'Pw02'),
                               ('uc3', 'SRB-0000003-001', 'Pw03VMBIND'), ('uc4', 'SRB-0000004-001', 'Pw04')],
                              columns=['uniquecontrast', 'srbnumber', 'plate'])
        out = px.fn.fbx_dates(self.px_dates, report, self.cdd, verbose=False)
        # the PX_DATES day for uc1, the latest CDD day for uc2 and uc3, nothing for uc4
        self.assertEqual(out, {'uc1': '2026-06-16', 'uc2': '2026-08-18', 'uc3': '2026-08-18'})
        # without cdd: the FBX rows of PX_DATES that have a day
        self.assertEqual(px.fn.fbx_dates(self.px_dates, verbose=False), {'uc1': '2026-06-16'})

    def test_nothing_to_date(self):
        """Input: PX_DATES dates every experiment. Expected: the CDD step adds nothing and does not fail. Rationale:
        the normal case once the database has a datestamp."""
        report = pd.DataFrame([('uc1', 'SRB-0000001-001', 'Pw01')], columns=['uniquecontrast', 'srbnumber', 'plate'])
        # the empty lookup still gives the PX_DATES dict
        self.assertEqual(px.fn.fbx_dates(self.px_dates, report, self.cdd, verbose=False), {'uc1': '2026-06-16'})

    def test_cdd_pair_value_no_batch_fallback(self):
        """Input: a known batch on a plate that CDD does not list, and the same batch on a name that holds a listed
        Pw plate. Expected: NaN, then the CDD day. Rationale: a batch alone can point to another screen (an Evotec
        batch run again on a Serac plate)."""
        exp = pd.DataFrame([('SRB-0000002-001', 'Pw99'), ('SRB-0000002-001', 'DGN_A1_Pw02')], columns=['MoleculeBatchID', 'MSPlate'])
        v = px.fn.cdd_pair_value(exp, self.cdd, 'date', 'max')
        # no pair for Pw99
        self.assertTrue(pd.isna(v.iloc[0]))
        # the Pw02 inside the second name matches
        self.assertEqual(v.iloc[1], pd.Timestamp('2026-08-18'))

    def test_dg_plate_at_the_start_of_the_name(self):
        """Input: CDD lists a batch on its primary DG plate only; the report has the batch on that plate under a
        validation name (without and with underscores) and under a primary name whose Pw plate CDD does not list
        for the batch, the batch on another DG plate, and another batch on the same plate. Expected: the CDD day for
        the three names of the batch's plate (also through fbx_dates); NaN for the other plate and the other batch.
        Rationale: user decision 2026-12-09 (rule B); still no batch-only fallback."""
        cdd = pd.concat([self.cdd, pd.DataFrame([('SRB-0000005-002', 'DG45_A01', pd.Timestamp('2026-07-24'))],
                                                columns=self.cdd.columns)], ignore_index=True)
        report = pd.DataFrame([('uc5', 'SRB-0000005-002', 'DG45VDA01KO'), ('uc6', 'SRB-0000005-002', 'DG45VD_A01_WT'),
                               ('uc10', 'SRB-0000005-002', 'DG45_A01_Pw01'), ('uc7', 'SRB-0000005-002', 'DG46VDA01KO'),
                               ('uc8', 'SRB-0000006-001', 'DG45VDA01KO')],
                              columns=['uniquecontrast', 'srbnumber', 'plate'])
        v = px.fn.cdd_pair_value(report, cdd, 'date', 'max', batch_col='srbnumber', plate_col='plate')
        # the batch's primary DG plate dates the three names of that plate
        self.assertEqual(v.iloc[:3].tolist(), [pd.Timestamp('2026-07-24')] * 3)
        # another DG plate, or another batch on the same plate: no day
        self.assertTrue(v.iloc[3:].isna().all())
        # the date step of load_rds_fbx: uc1 from PX_DATES, then the three experiments of the batch's DG plate
        self.assertEqual(px.fn.fbx_dates(self.px_dates, report, cdd, verbose=False),
                         {'uc1': '2026-06-16', 'uc5': '2026-07-24', 'uc6': '2026-07-24', 'uc10': '2026-07-24'})

    def test_cdd_px_sources_reads_readouts(self):
        """Input: two fake protocol rows, the second with no Source and no Date. Expected: (batch, plate, source, date)
        by readout name, source upper-cased, date read from dd.mm.yyyy, NA / NaT when missing. Rationale: the CDD
        helpers are faked, so nothing goes over the network."""
        from types import SimpleNamespace
        from unittest import mock
        rows = [{'readouts': {'11': {'value': 'SRB-0000001-001'}, '12': {'value': 'Pw01'}, '13': {'value': ' Evotec '},
                              '14': {'value': '18.08.2026'}}},
                {'readouts': {'11': {'value': 'SRB-0000002-001'}, '12': {'value': 'Plate1'}}}]
        fake_lib = SimpleNamespace(load_token=lambda path: 'fake-token', make_session=lambda token: 'session')
        fake_pd = SimpleNamespace(readout_names=lambda s, v, p: {11: 'Molecule-Batch ID', 12: 'MSPlate', 13: 'Source', 14: 'Date'},
                                  protocol_rows=lambda s, v, p: rows)
        with mock.patch.dict(sys.modules, {'get_library': fake_lib, 'get_protocol_data': fake_pd}):
            out = px.fn.cdd_px_sources(121861)
        # the documented columns, one row per protocol row
        self.assertEqual(out.columns.tolist(), ['molecule_batch_identifier', 'plate', 'source', 'date'])
        # the source stripped and upper-cased, the day as a timestamp
        self.assertEqual((out.loc[0, 'source'], out.loc[0, 'date']), ('EVOTEC', pd.Timestamp('2026-08-18')))
        # a missing readout gives NA / NaT
        self.assertTrue(pd.isna(out.loc[1, 'source']) and pd.isna(out.loc[1, 'date']))


class TestPruneVolcanoes(unittest.TestCase):
    """python/prune_volcanoes.py (2026-10-23), local folder only: it deletes the volcano SVGs that the page does not
    use, and nothing in a dry run or when the page uses a missing file. (The --s3 part uses the publish targets.)"""

    def _run(self, used, files, *flags, gid=None, gfiles=()):
        """Fake build folder; gid writes a __VPOS__ index id into data.js and gfiles go to volcanoes_px/gpos/.
        Returns (result, volcanoes_px listing) and keeps the gpos listing in self.gleft."""
        import subprocess, tempfile
        tmp = tempfile.TemporaryDirectory()
        d = os.path.join(tmp.name, 'interfaces')
        os.makedirs(os.path.join(d, 'volcanoes_px', 'gpos'))
        with open(os.path.join(d, 'Serac_Px_interface.html'), 'w') as f:
            f.write(f'<html>{used[0]}</html>')
        with open(os.path.join(d, 'Serac_Px_interface_data.js'), 'w') as f:
            f.write(json.dumps({'pl': used[1:]}) + '\n')
            if gid:
                f.write('window.__VPOS__ = JSON.parse(' + json.dumps(json.dumps({'id': gid})) + ');\n')
        for n in files:
            open(os.path.join(d, 'volcanoes_px', n), 'w').close()
        for n in gfiles:
            open(os.path.join(d, 'volcanoes_px', 'gpos', n), 'w').close()
        r = subprocess.run([sys.executable, 'python/prune_volcanoes.py', d, *flags], capture_output=True, text=True)
        left = sorted(f for f in os.listdir(os.path.join(d, 'volcanoes_px')) if f != 'gpos')
        self.gleft = sorted(os.listdir(os.path.join(d, 'volcanoes_px', 'gpos')))
        tmp.cleanup()
        return r, left

    def test_prune_gene_search_files(self):
        """Input: a page that uses a and b, with index id i1; gpos holds a and b with i1, c with i1 (an unused image),
        a with the old id i0, and genes.json. Expected: --apply deletes the c and i0 files only; a missing i1 file
        of a used image stops the script. Rationale: each data change leaves position files, as it leaves SVGs."""
        a, b, c = 'a' * 16, 'b' * 16, 'c' * 16
        gfiles = [f'{a}.i1.js', f'{b}.i1.js', f'{c}.i1.js', f'{a}.i0.js', 'genes.json']
        r, _ = self._run([a + '.svg', b + '.svg'], [a + '.svg', b + '.svg'], '--apply', gid='i1', gfiles=gfiles)
        # only the files of the used images with the page's index id stay (and the build-only index)
        self.assertEqual(self.gleft, sorted([f'{a}.i1.js', f'{b}.i1.js', 'genes.json']))
        self.assertIn('local gpos: page uses 2 | folder has 4 | used but missing 0 | not used 2 ', r.stdout)
        r, _ = self._run([a + '.svg', b + '.svg'], [a + '.svg', b + '.svg'], '--apply', gid='i1', gfiles=gfiles[:1])
        # a used image without its position file stops the script before any delete
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.gleft, [f'{a}.i1.js'])

    def test_prune_local(self):
        """Input: a page that uses a and b (one name in the HTML, one in data.js); the folder holds a, b, c and
        positions.json. Expected: a dry run deletes nothing; --apply deletes only c. Rationale: the data-keyed names
        leave the old files after each data change."""
        a, b, c = 'a' * 16 + '.svg', 'b' * 16 + '.svg', 'c' * 16 + '.svg'
        files = [a, b, c, 'positions.json']
        r_dry, left_dry = self._run([a, b], files)
        r_apply, left_apply = self._run([a, b], files, '--apply')
        # the dry run deletes nothing and counts one unused file
        self.assertEqual(left_dry, sorted(files))
        self.assertIn('not used 1 ', r_dry.stdout)
        # --apply deletes only the unused svg
        self.assertEqual(left_apply, sorted([a, b, 'positions.json']))

    def test_stop_when_page_uses_a_missing_file(self):
        """Input: a page that uses a file that the folder lacks. Expected: a non-zero exit and no delete, also with
        --apply. Rationale: a page with missing images means a broken build; a delete then could remove good files."""
        a, d, c = 'a' * 16 + '.svg', 'd' * 16 + '.svg', 'c' * 16 + '.svg'
        r, left = self._run([a, d], [a, c], '--apply')
        # the script stops before any delete
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(left, sorted([a, c]))


class TestExpatImportOrder(unittest.TestCase):
    """RDKit's ChemDraw library holds its own copy of expat and exports its XML_* functions. If RDKit
    Draw loads libexpat before Python's XML parser does, a later ElementTree parse (the volcano SVG)
    crashes with a segfault. functions.py imports ElementTree at the top, so expat loads first."""

    def test_rdkit_draw_then_volcano_svg(self):
        """Input: a child process imports python.functions, draws CCO with RDKit, then renders a
        volcano SVG. Expected: exit code 0. Rationale: before the fix this order crashed in
        ElementTree.fromstring; a child process keeps a crash from stopping the test runner."""
        import subprocess
        code = (
            "import python.functions as fn, pandas as pd\n"
            "from rdkit import Chem\n"
            "from rdkit.Chem import Draw\n"
            "Draw.MolToImage(Chem.MolFromSmiles('CCO'), size=(100, 100))\n"
            "df = pd.DataFrame({'compound': ['uc', 'uc'], 'genes': ['G1', 'G2'], 'logfc': [-2.0, 2.0],\n"
            "                   'pvalue': [1e-2, 1e-2], 'significant': [1, 1]})\n"
            "svg, geom = fn._volcano_base_svg(df, 'uc', key='compound')\n"
            "assert svg and geom\n")
        r = subprocess.run([sys.executable, '-c', code], cwd=_REPO_ROOT, capture_output=True, text=True,
                           timeout=300)
        # exit code 0 = no segfault (-11), and the SVG and its geometry exist
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])


class TestUbiExperiments(unittest.TestCase):
    """px.ubi_experiments (2026-12-02): the plots of the Ubiquitinomics section of the Compound tab, from the report."""

    def test_order_title_and_newest_insert(self):
        """Input: a report with one experiment on two batches, an older insert of an experiment (30min, id 3) under its
        newest one (15min, id 4), a Bz experiment at '1h', and a time without a number whose name holds Bz2 and a Bz
        reference. Expected: one row per (experiment, batch) from the newest insert, sorted by batch then minutes
        ('1h' = 60), titled 'batch · time', with ' · Bz' for the compound-with-Bz experiment only. Rationale: user
        decisions 2026-12-01 / 12-02 (shortest time first; Bz shown; the report time wins over the name)."""
        rep = pd.DataFrame({'id': [1, 2, 5, 3, 4, 6],
                            'uniqueubicontrast': ['E1', 'E1', 'E2', 'E3', 'E3', 'E4'],
                            'molecule_batch_id': ['B1', 'B2', 'B3', 'B3', 'B3', 'B4'],
                            'timepoint': ['15min', '15min', '1h', '30min', '15min', 'n/a']})
        names = pd.Series({'E1': 'M1 - DMSO', 'E2': 'M3-001_60_Bz - DMSO_60', 'E3': 'M3-001 - DMSO', 'E4': 'M4_Bz2 - DMSO_Bz'})
        e = px.ubi_experiments(rep, names)
        # one row per (experiment, batch), in batch then time order
        self.assertEqual(list(zip(e['uniqueubicontrast'], e['molecule_batch_id'])),
                         [('E1', 'B1'), ('E1', 'B2'), ('E3', 'B3'), ('E2', 'B3'), ('E4', 'B4')])
        # the newest insert of E3 (15min), an hour in minutes
        self.assertEqual(e['minutes'].tolist()[:4], [15.0, 15.0, 15.0, 60.0])
        # a time without a number has no minutes
        self.assertTrue(np.isnan(e['minutes'].iloc[4]))
        # the title: batch · time, and Bz only after a compound with Bz
        self.assertEqual(e['title'].tolist(), ['B1 · 15min', 'B2 · 15min', 'B3 · 15min', 'B3 · 1h · Bz', 'B4 · n/a'])


class TestUbiPlots(unittest.TestCase):
    """fn.write_ubi_plots (2026-12-02): the images, the site files and the page data of the Ubiquitinomics section."""

    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.tmp = tempfile.TemporaryDirectory()
        cls.page = os.path.join(cls.tmp.name, 'interfaces')
        cls.udir = os.path.join(cls.page, 'ubiquitinomics_px')
        cls.e, cls.sites, cls.ids = _ubi_fixture(_pipeline()[2].compounds_df)
        cls.ubi = px.fn.write_ubi_plots(cls.e, cls.sites, cls.udir, cls.page)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _site_file(self, image):
        import re
        js = open(os.path.join(self.udir, 'upos', image[:-4] + '.js')).read()
        m = re.fullmatch(r'window\.__uposAdd && __uposAdd\((".*?"), (\[.*?\]), JSON\.parse\((".*")\)\);\n', js, re.S)
        return json.loads(m.group(1)), json.loads(m.group(2)), json.loads(json.loads(m.group(3)))

    def test_page_data(self):
        """Expected: one entry per plot in page order (batch A 15min, A 30min, B Bz), the plot indexes of each batch,
        the folder relative to the page, and the genes of the plots. Rationale: the page shows the plots of the row's
        batch, shortest time first (user decision 2026-12-01)."""
        a, b, _ = self.ids
        # the folder, relative to the page
        self.assertEqual(self.ubi['base'], 'ubiquitinomics_px')
        # the titles in page order
        self.assertEqual([t for _, t in self.ubi['exp']], [f'{a} · 15min', f'{a} · 30min', f'{b} · 15min · Bz'])
        # the plots of each batch
        self.assertEqual(self.ubi['bat'], {a: [0, 1], b: [2]})
        # the genes of the plots, for the gene search
        self.assertEqual(set(self.ubi['genes']), {f'UG_{i:02d}' for i in range(50)} | set(self.ids[2]))

    def test_files_and_names(self):
        """Expected: one image and one site file per experiment, named by 12 hex characters. Rationale: a 16-hex '.svg'
        name in the page is a volcano for prune_volcanoes.py, which stops when volcanoes_px lacks it."""
        import re
        imgs = sorted(f for f in os.listdir(self.udir) if f.endswith('.svg'))
        # one image per experiment, the images of the page data
        self.assertEqual(sorted({f for f, _ in self.ubi['exp']}), imgs)
        self.assertEqual(len(imgs), 3)
        for f in imgs:
            # 12 hex characters
            self.assertRegex(f, r'^[0-9a-f]{12}\.svg$')
            # not a volcano name for the prune
            self.assertEqual(re.findall(r'[0-9a-f]{16}\.svg', f), [])
            # the site file of the image
            self.assertTrue(os.path.exists(os.path.join(self.udir, 'upos', f[:-4] + '.js')))

    def test_svg_titles_on_significant_up_sites(self):
        """Expected: the image of the Bz experiment has a <title> on each significant up site (significant, logfc >= 0)
        with its name, and on no other site. Rationale: user decision 2026-12-01, the other site names on hover."""
        import re
        s = self.sites[self.sites['uniqueubicontrast'] == 'UB']
        up = s[s['significant'] & (s['logfc'] >= 0)]
        svg = open(os.path.join(self.udir, self.ubi['exp'][2][0])).read()
        # one title per significant up site, with its name
        self.assertGreater(len(up), 0)
        self.assertEqual(sorted(re.findall(r'<title>([^<]*)</title>', svg)), sorted(up['genes_ptm']))

    def test_site_file(self):
        """Expected: the site file of a plot calls __uposAdd with its image name, the 4 axes limits around the data, and
        each site under the genes of its row, with its logfc and log10(se_coeff). Rationale: the page draws the sites
        of the row's gene and of the pinned genes over the image from this file."""
        img = self.ubi['exp'][0][0]
        name, lim, pos = self._site_file(img)
        s = self.sites[self.sites['uniqueubicontrast'] == 'UA15']
        g = self.ids[2][0]
        # the image name
        self.assertEqual(name, img)
        # the axes hold every site
        self.assertLess(lim[0], s['logfc'].min()); self.assertGreater(lim[1], s['logfc'].max())
        self.assertLess(lim[2], np.log10(s['se_coeff']).min()); self.assertGreater(lim[3], np.log10(s['se_coeff']).max())
        # the three sites of a row gene, with their values
        self.assertEqual(sorted(pos[g]), [[f'{g}_K{k}', 0.8, -1.0] for k in (1, 2, 3)])
        # every site has an entry
        self.assertEqual(sum(len(v) for v in pos.values()), len(s))

    def test_site_label(self):
        """Input: isoform sites of one gene, a site of two genes, a name with another form, an empty name. Expected: the
        parts of the gene, once each; else the whole name; else the gene. Rationale: `genes_ptm` has one name per
        accession of the protein group (wiki: the ubiquitinomics tables)."""
        lab = px.fn._ubi_site_label
        # isoforms of one gene: both parts, once each
        self.assertEqual(lab('PCM1_K123;PCM1_K456;PCM1_K123', 'PCM1'), 'PCM1_K123;PCM1_K456')
        # a site of two genes: the part of the gene
        self.assertEqual(lab('HSPA1A_K77;HSPA1B_K77', 'HSPA1B'), 'HSPA1B_K77')
        # no part of the gene: the whole name
        self.assertEqual(lab('X_Y_K1', 'Y'), 'X_Y_K1')
        # no name: the gene
        self.assertEqual(lab('', 'Z'), 'Z')

    def test_cache(self):
        """Input: the same data a second time, then one changed site in the Bz experiment. Expected: the second time gives
        the same names and writes no file; the change gives a new name to that experiment only. Rationale: a data
        change renders again, the same data stays a cache hit (as the volcano names, 2026-10-23)."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            udir = os.path.join(d, 'ubiquitinomics_px')
            first = px.fn.write_ubi_plots(self.e, self.sites, udir, d)
            stamp = {f: os.path.getmtime(os.path.join(udir, f)) for f in os.listdir(udir) if f.endswith('.svg')}
            again = px.fn.write_ubi_plots(self.e, self.sites, udir, d)
            changed = self.sites.copy()
            changed.loc[changed['uniqueubicontrast'].eq('UB').idxmax(), 'logfc'] += 1
            third = px.fn.write_ubi_plots(self.e, changed, udir, d)
            # the same data: the same names, no file written again
            self.assertEqual(again['exp'], first['exp'])
            self.assertEqual({f: os.path.getmtime(os.path.join(udir, f)) for f in stamp}, stamp)
            # a changed experiment: a new name for it only
            self.assertEqual([x[0] != y[0] for x, y in zip(first['exp'], third['exp'])], [False, False, True])


class TestRdsUbi(unittest.TestCase):
    """DATA.load_rds_ubi (2026-12-02): the ubiquitinomics report and its sites from the Px database."""

    def test_load(self):
        """Input: a fake report table (an experiment on two batches, an older insert, a Bz experiment) and a fake sites
        query result with the text 'true' / 'false' (and one empty) in significant. Expected: UBI_EXPERIMENTS =
        ubi_experiments of the report with the names from the sites; UBI_SITES with a bool significant and no contrast;
        the report and the sites come from the tables of the config. Rationale: the 2026-12-02 tables."""
        from types import SimpleNamespace
        from unittest import mock
        params = SimpleNamespace(RDS_HOST='h', RDS_DATABASE='d', RDS_CRED_FILE='c', RDS_CA_BUNDLE='b',
                                 UBI_REPORT_TABLE='rep_t', UBI_SITES_TABLE='site_t')
        rep = pd.DataFrame({'id': [1, 2, 3, 4], 'uniqueubicontrast': ['E1', 'E1', 'E2', 'E2'],
                            'molecule_batch_id': ['B1', 'B2', 'B3', 'B3'], 'timepoint': ['15min', '15min', '30min', '15min']})
        sites = pd.DataFrame({'uniqueubicontrast': ['E1', 'E1', 'E2', 'E2'],
                              'contrast': ['M1 - DMSO', 'M1 - DMSO', 'M3-001_60_Bz - DMSO_60', 'M3-001_60_Bz - DMSO_60'],
                              'genes': ['G1', 'G2', 'G1', 'G3;G3'], 'genes_ptm': ['G1_K1', 'G2_K2', 'G1_K1', 'G3_K3;G3_K9'],
                              'logfc': [0.5, -0.2, 1.1, 0.0], 'se_coeff': [0.1, 0.2, 0.05, 0.3],
                              'significant': ['true', 'false', 'TRUE', np.nan]})
        data = px.DATA()
        with mock.patch.object(px.fn, 'rds_table', return_value=rep) as rt, mock.patch.object(px.fn, 'rds_query', return_value=sites) as rq:
            data.load_rds_ubi(params)
        # the report table of the config
        self.assertEqual(rt.call_args.args[0], 'rep_t')
        # the sites query reads the sites table, limited to the report experiments
        self.assertIn("Identifier('site_t')", repr(rq.call_args.args[0]))
        self.assertIn("Identifier('rep_t')", repr(rq.call_args.args[0]))
        # one plot per (experiment, batch), the newest insert, the Bz title from the experiment name
        self.assertEqual(data.UBI_EXPERIMENTS['title'].tolist(), ['B1 · 15min', 'B2 · 15min', 'B3 · 15min · Bz'])
        # a bool significant ('true' in any case; empty -> False), and no contrast column
        self.assertEqual(data.UBI_SITES['significant'].tolist(), [True, False, True, False])
        self.assertNotIn('contrast', data.UBI_SITES)


class TestUbiCheckpoint(unittest.TestCase):
    """get_iface keeps the Ubiquitinomics plots with the render inputs (2026-12-02)."""

    def test_save_and_load(self):
        """Input: the synthetic build with made-up plots on DATA (IFACE_OVERWRITE true), then two loads (false), with
        and without UBI_REPORT_TABLE. Expected: the build saves ubi_experiments / ubi_sites.parquet and keeps the plots
        on OUTPUT; the load with the key reads them back; the load without it has no plots. Rationale: a render from
        the checkpoint keeps the section, and the config key turns it off."""
        import copy, tempfile
        params, _, built = _pipeline()
        with tempfile.TemporaryDirectory() as d:
            p = copy.copy(params)
            p.IFACE_DIR = d
            data, out = px.DATA(), px.OUTPUT()
            for m in ('load_chemical_lib_df', 'load_old_df', 'load_new_df', 'get_contaminants_and_controls', 'get_gene_research'):
                getattr(data, m)(p)
            data.UBI_EXPERIMENTS, data.UBI_SITES, _ = _ubi_fixture(built.compounds_df)
            out.combine_datasets(data, p)
            out.get_de_validated(data, p)
            out.get_iface(data, p)
            # the build keeps and saves the plots
            self.assertIs(out.ubi_experiments, data.UBI_EXPERIMENTS)
            self.assertTrue(os.path.exists(os.path.join(d, 'ubi_experiments.parquet')))
            self.assertTrue(os.path.exists(os.path.join(d, 'ubi_sites.parquet')))
            loads = []
            for key in ('px_ubiquitinomics_glues_report', None):
                q = copy.copy(p)
                q.IFACE_OVERWRITE, q.UBI_REPORT_TABLE = False, key
                o = px.OUTPUT()
                o.get_iface(px.DATA(), q)
                loads.append(o)
        # the load with the key reads the plots back
        pd.testing.assert_frame_equal(loads[0].ubi_experiments, out.ubi_experiments)
        pd.testing.assert_frame_equal(loads[0].ubi_sites, out.ubi_sites)
        # the load without the key has no plots
        self.assertIsNone(loads[1].ubi_experiments)


class TestUbiSection(unittest.TestCase):
    """The Ubiquitinomics section of the Compound tab in the page (2026-12-02): __UBI__, the files and the client code."""

    @classmethod
    def setUpClass(cls):
        cls.params, cls.data, cls.output = _pipeline()
        cls.out_dir = 'tmp/out_ubi'
        cls.output.ubi_experiments, cls.output.ubi_sites, cls.ids = _ubi_fixture(cls.output.compounds_df)
        try:
            cls.output.build_interface(cls.data, cls.params, cls.out_dir)
        finally:
            cls.output.ubi_experiments = cls.output.ubi_sites = None

    def _ubi(self, out_dir):
        import re
        js = open(os.path.join(out_dir, 'interfaces', 'Serac_Px_interface_data.js')).read()
        m = re.search(r'window\.__UBI__ = (null|JSON\.parse\((".*?")\));\n', js)
        return None if m.group(1) == 'null' else json.loads(json.loads(m.group(2)))

    def test_page_data(self):
        """Expected: __UBI__ holds the plots of the two batches in page order, the folder next to the HTML, and, for the
        gene search, only the genes that no volcano measures (the UG_* genes, not the panel genes of batch A).
        Rationale: the panel genes are in the volcano search index already."""
        u, (a, b, genes) = self._ubi(self.out_dir), self.ids
        # the plots of each batch, in time order
        self.assertEqual(u['bat'], {a: [0, 1], b: [2]})
        self.assertEqual([t for _, t in u['exp']], [f'{a} · 15min', f'{a} · 30min', f'{b} · 15min · Bz'])
        # the image folder next to the HTML, with the images
        self.assertEqual(u['base'], 'ubiquitinomics_px')
        for f, _ in u['exp']:
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, 'interfaces', 'ubiquitinomics_px', f)))
        # the search genes: only the genes that no volcano measures
        self.assertEqual(set(u['genes']), {f'UG_{i:02d}' for i in range(50)})

    def test_client_wired(self):
        """Expected: the page code has the section (a Proteomics and an Ubiquitinomics bar in an open row, the plots of
        the row's batch), the overlay (the row gene's sites in red, the pinned genes, 'no site:'), the site file loader,
        and the search genes. Rationale: user decisions 2026-12-01 / 12-02 (picture: the plots under the proteomics
        volcanoes)."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # an open row of a batch with plots: the bars, and the plots of the batch; no section for another batch
        self.assertIn("(u ? '<div class=\"vsec\">Proteomics</div>' : '')", html)
        self.assertIn("var h = '<div class=\"vsec\">Ubiquitinomics</div>", html)
        self.assertIn('var ix = UBI ? UBI.bat[r.mbid] || [] : [];\n      if (!ix.length) return "";', html)
        # the overlay runs with each redraw of the volcano rings
        self.assertIn('if (UBI) placeUbi();', html)
        # the overlay names the genes without a site in the plot
        self.assertIn('n.textContent = "no site: " + um.miss.join(", ");', html)
        # a "-" row (a batch with no hit): no row gene in the legend or in the overlay
        self.assertIn("significant up' + (r.gene === \"-\" ? '' : '<span class=\"udot\"", html)
        self.assertIn('(g === "-" ? [] : [g]).concat(volPins.filter(', html)
        # the site file of a plot, loaded when a row shows it
        self.assertIn('s.src = UBI.base + "/upos/" + fn.replace(/[.]svg$/, "") + ".js";', html)
        # the genes of the plots join the volcano search
        self.assertIn('if (VPOS && UBI) UBI.genes.forEach(', html)

    def test_plot_download(self):
        """Expected: each plot has the download icon of the volcanoes, and its PNG has 'Ubiquitinomics · ' in the title
        and the sites of the overlay (ubiMarks, shared with placeUbi). Rationale: user request 2026-12-09 ("downloadable
        just like the proteomics plots")."""
        html = open(os.path.join(self.out_dir, 'interfaces', 'Serac_Px_interface.html')).read()
        # the icon of the volcanoes on each plot
        self.assertIn("+ '<span class=\"vdl\" title=\"Save this plot as PNG\">' + VDL_ICON + '</span></div></div>';", html)
        # the second title line names the plot kind
        self.assertIn('(wrap.classList.contains("uwrap") ? "Ubiquitinomics · " : "") + sub];', html)
        # the PNG draws the same sites as the overlay
        self.assertIn('var um = wrap.classList.contains("uwrap") ? ubiMarks(wrap) : null;', html)
        self.assertIn('var um = ubiMarks(wrap), A = UBI.axrect; if (!um) return;', html)

    def test_no_section_without_data(self):
        """Input: the same build without plots. Expected: __UBI__ = null and no ubiquitinomics_px folder. Rationale: a
        build without UBI_REPORT_TABLE (or from Dropbox) keeps the Compound tab as before."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.output.build_interface(self.data, self.params, d)
            # no page data
            self.assertIsNone(self._ubi(d))
            # no folder
            self.assertFalse(os.path.exists(os.path.join(d, 'interfaces', 'ubiquitinomics_px')))


if __name__ == '__main__':
    unittest.main(verbosity=2)
