"""Settings > Defaults: what New Job and Build Job start with."""
import unittest

from qs import defaults as D
from qs import library as L
from qs import newfrom as NF
from qs import ops as O
from qs import orient as om


class Defaults(unittest.TestCase):
    def test_relief_end_mill(self):
        size = lambda v: D.get({'defaults': {'relief_tool_cm': v}})['relief_tool_cm']
        self.assertEqual((size(0.635), size(0), size(None), size('x')), (0.635, 0.15875, 0.15875, 0.15875))

    def test_relief_style(self):
        style = lambda v: D.get({'defaults': {'relief_style': v}})['relief_style']
        self.assertEqual((style('drilled'), style('mill'), style('x'), style(None)), ('drilled', 'mill', 'mill', 'mill'))

    def test_dovetail_prep_sizes(self):
        get = lambda **v: D.get({'defaults': v})
        self.assertEqual(get()['slot_cutter_cm'], 0.3175)                       # 1/8"
        self.assertEqual(get(slot_cutter_cm=0.4)['slot_cutter_cm'], 0.4)
        for bad in (0, -1, 0.5, 'x', None, True):                               # 5 mm doesn't fit the slot
            self.assertEqual(get(slot_cutter_cm=bad)['slot_cutter_cm'], 0.3175)
        self.assertEqual(get(line_past_cm=-0.1)['line_past_cm'], 0.3)

    def test_no_settings_gives_built_in(self):
        self.assertEqual(D.get({}), D.BUILT_IN)
        self.assertEqual(D.get(None), D.BUILT_IN)
        self.assertEqual(D.get({'defaults': 'junk'}), D.BUILT_IN)
        self.assertEqual(D.BUILT_IN['op2_offset'], 2)                 # G55
        self.assertEqual(D.BUILT_IN['stock_mode'], om.MODE_REL_BOX)

    def test_saved_choices_read_back(self):
        cfg = {'defaults': {'part_from': 'here', 'newfrom_part_from': 'panel', 'face_is': 'up',
                            'setups': 2,
                            'op2_offset': 4, 'stock_mode': om.MODE_FIX_CYL, 'generate': 'yes', 'setup_notes': 'yes', 'show_first_op': 'yes',
                            'jaw_rows': 'yes',
                            'milling_buttons': ['QuickStack_SoftJaws'], 'op1_stack': 's1', 'op2_stack': 's2',
                            'prep_from': 'lib-url', 'op1_template': 'u1', 'op2_template': '', 'softjaw_template': 'last',
                            'op1_clear_cm': 0.0508, 'relief_tool_cm': 0.635, 'relief_style': 'drilled', 'bolt_clear_cm': 0.1,
                            'slot_cutter_cm': 0.3, 'plunge_clear_cm': 0.2, 'line_past_cm': 0.0}}
        self.assertEqual(D.get(cfg), cfg['defaults'])

    def test_new_from_job_part_from(self):
        self.assertEqual(D.get({})['newfrom_part_from'], 'file')
        self.assertEqual(D.get({'defaults': {'newfrom_part_from': 'panel'}})['newfrom_part_from'], 'panel')
        # New From Job always copies: "work in it" isn't one of its choices.
        self.assertEqual(D.get({'defaults': {'newfrom_part_from': 'here'}})['newfrom_part_from'], 'file')
        # Separate from New Job's.
        got = D.get({'defaults': {'part_from': 'here', 'newfrom_part_from': 'open'}})
        self.assertEqual((got['part_from'], got['newfrom_part_from']), ('here', 'open'))

    def test_unknown_values_fall_back_one_by_one(self):
        cfg = {'defaults': {'part_from': 'zip', 'face_is': 'up',
                            'op2_offset': 1, 'stock_mode': 'sphere'}}                       # G54 is OP 1's
        got = D.get(cfg)
        self.assertEqual(got['face_is'], 'up')
        self.assertEqual(got['part_from'], D.BUILT_IN['part_from'])
        self.assertEqual(got['op2_offset'], 2)
        self.assertEqual(got['stock_mode'], om.MODE_REL_BOX)

    def test_generate_toolpaths(self):
        # Off until someone turns it on: a new setting reaches everyone who updates, and generating
        # from an add-in has crashed Fusion.
        self.assertEqual(D.BUILT_IN['generate'], D.GEN_NO)
        self.assertFalse(D.generate({}))
        self.assertFalse(D.generate({'defaults': {'part_from': 'file'}}))   # Settings saved before 0.45
        self.assertFalse(D.generate({'prep_generate': True}))         # the old Prep tick box isn't it
        self.assertTrue(D.generate({'defaults': {'generate': 'yes'}}))
        self.assertFalse(D.generate({'defaults': {'generate': False}}))   # unknown: built-in
        self.assertEqual([k for k, _ in D.GENERATE_LABELS], list(D.GENERATE))

    def test_op1_jaw_clearance(self):
        def got(v):
            return D.get({'defaults': {'op1_clear_cm': v}})['op1_clear_cm']
        self.assertEqual((got(0.0508), got(0)), (0.0508, 0.0))
        for bad in (-1, 'x', True, None, float('nan')):
            self.assertEqual(got(bad), 0.0)

    def test_milling_buttons(self):
        def got(v):
            return D.get({'defaults': {'milling_buttons': v}})['milling_buttons']
        self.assertEqual(D.get({})['milling_buttons'],
                         ['QuickStack_NewJob', 'QuickStack_Orient', 'QuickStack_SoftJaws'])
        self.assertEqual(got([]), [])                                 # none ticked is a choice
        self.assertEqual(got(['QuickStack_SoftJaws', 'gone', 'QuickStack_NewJob']),
                         ['QuickStack_NewJob', 'QuickStack_SoftJaws'])   # toolbar order
        self.assertEqual(got('junk'), D.MILLING_BUILT_IN)

    def test_orient_start_values(self):
        cfg = {'defaults': {'op2_offset': 5, 'stock_mode': om.MODE_FIX_BOX}}
        # A new job starts from Settings.
        self.assertEqual(D.start_value('op2_offset', None, False, cfg), 5)
        self.assertEqual(D.start_value('stock_mode', None, False, cfg), om.MODE_FIX_BOX)
        # A job's own saved choice wins (built job, or a New From Job parent's).
        rec = {'op2_offset': 3}
        self.assertEqual(D.start_value('op2_offset', rec, False, cfg), 3)
        # A job built before these were saved keeps what it was built with, not today's Settings.
        self.assertEqual(D.start_value('op2_offset', {'machine': 'm'}, True, cfg), 2)
        self.assertEqual(D.start_value('stock_mode', None, True, cfg), om.MODE_REL_BOX)



class PrepTemplate(unittest.TestCase):
    CFG = {'prep_template': 'C:/prep.f3dhsm-template'}
    LIB = dict(CFG, defaults={'prep_from': 'lib-url'})

    def test_the_file_someone_already_set_is_still_used(self):
        self.assertEqual(D.prep_start({}, self.CFG), D.PREP_FILE)
        self.assertEqual(D.prep_source(D.PREP_FILE, self.CFG), ('C:/prep.f3dhsm-template', None))
        self.assertEqual(D.prep_source(None, {}), (None, None))
        for bad in ('', None, 3):
            self.assertEqual(D.get({'defaults': {'prep_from': bad}})['prep_from'], D.PREP_FILE)

    def test_one_from_the_library(self):
        self.assertEqual(D.prep_start({}, self.LIB), 'lib-url')
        self.assertEqual(D.prep_source('lib-url', self.LIB), (None, 'lib-url'))

    def test_the_jobs_choice_wins(self):
        self.assertEqual(D.prep_start({'prep': 'other'}, self.LIB), 'other')
        self.assertEqual(D.prep_start({'prep': D.PREP_NONE}, self.LIB), D.PREP_NONE)
        self.assertEqual(D.prep_source(D.PREP_NONE, self.LIB), (None, None))
        self.assertEqual(D.prep_source(D.PREP_FILE, self.LIB), ('C:/prep.f3dhsm-template', None))

    def test_parents_operations(self):                       # anything they're missing: as before
        self.assertEqual(D.prep_source(D.TPL_PARENT, self.LIB), (None, 'lib-url'))


class BuiltIns(unittest.TestCase):
    def test_name_no_stack(self):
        self.assertEqual((D.BUILT_IN['op1_stack'], D.BUILT_IN['op2_stack']), ('', ''))

    def test_part_from_a_file(self):
        self.assertEqual(D.get({})['part_from'], 'file')


class SetupsStart(unittest.TestCase):
    def start(self, rec, built, setups):
        return O.start_count(rec, built, D.get({'defaults': {'setups': setups}})['setups'])

    def test_new_job(self):
        self.assertEqual(D.get({})['setups'], 1)
        self.assertEqual(self.start({}, False, 2), 2)
        for bad in (0, 7, '2', None):
            self.assertEqual(self.start({}, False, bad), 1)

    def test_another_add_ins_job_counts_as_new(self):
        self.assertEqual(self.start(NF.start_seed(stock_cm=(5, 5, 2)), False, 3), 3)

    def test_a_job_and_new_from_job_keep_their_own(self):
        self.assertEqual(self.start({'op_count': 1}, True, 3), 1)
        self.assertEqual(self.start({'op_count': 1, 'stack': 'a'}, False, 3), 1)
        self.assertEqual(self.start({'machine': 'm'}, True, 3), 2)              # older job: had OP 2


class StackStarts(unittest.TestCase):
    CFG = {'defaults': {'op1_stack': 's1', 'op2_stack': 's2'}}

    def test_new_job_starts_with_the_defaults(self):
        self.assertEqual(D.stack_start('op1', {}, False, self.CFG), 's1')
        self.assertEqual(D.stack_start('op2', None, False, self.CFG), 's2')
        self.assertEqual(D.stack_start('op1', {}, False, {}), '')              # none chosen in Settings
        self.assertEqual(D.get({'defaults': {'op1_stack': 7}})['op1_stack'], '')

    def test_saved_stack_wins(self):
        rec = {'stack': 'a', 'stack_op2': 'b', 'op_count': 2}
        for built in (True, False):                                            # a job, a New From Job seed
            self.assertEqual(D.stack_start('op1', rec, built, self.CFG), 'a')
            self.assertEqual(D.stack_start('op2', rec, built, self.CFG), 'b')

    def test_no_stack_is_a_choice(self):
        rec = {'stack': None, 'stack_op2': None, 'op_count': 2}
        for built in (True, False):
            self.assertIsNone(D.stack_start('op1', rec, built, self.CFG))
            self.assertIsNone(D.stack_start('op2', rec, built, self.CFG))
        self.assertIsNone(D.stack_start('op2', {'machine': 'm'}, True, self.CFG))   # older job: had OP 2

    def test_op2_added_later_starts_with_the_default(self):
        rec = {'stack': 'a', 'stack_op2': None, 'op_count': 1}
        self.assertEqual(D.stack_start('op2', rec, True, self.CFG), 's2')
        self.assertEqual(D.stack_start('op2', rec, False, self.CFG), 's2')

    def test_another_add_in_picking_only_the_stock_size(self):
        seed = NF.start_seed(stock_cm=(5, 5, 2))
        self.assertEqual(D.stack_start('op1', seed, False, self.CFG), 's1')
        self.assertEqual(D.stack_start('op2', seed, False, self.CFG), 's2')

    def test_machine_is_the_default_stacks(self):
        stacks = {'s1': {'id': 's1', 'machine': 'm2'}}
        self.assertEqual(D.start_machine({'m1': 'A', 'm2': 'B'}, stacks, self.CFG), 'B')
        self.assertIsNone(D.start_machine({'m1': 'A'}, stacks, self.CFG))      # its machine is gone
        self.assertIsNone(D.start_machine({'m1': 'A'}, {}, self.CFG))          # the stack is gone
        self.assertIsNone(D.start_machine({'m1': 'A'}, stacks, {}))


class TemplateStarts(unittest.TestCase):
    CFG = {'templates': {'op1': 'last1', 'op2': 'last2', 'op3': 'last3', 'softjaw': 'lastj'},
           'defaults': {'op1_template': 'def1', 'op2_template': '', 'softjaw_template': 'defj'}}

    def start(self, key, choices=None, rec=None, built=False, cfg=None):
        return D.template_start(key, choices, rec, built, self.CFG if cfg is None else cfg)

    def test_new_job(self):
        self.assertEqual([self.start(k) for k in ('op1', 'op2', 'softjaw', 'op3')], ['def1', '', 'defj', ''])

    def test_last_one_used_until_a_default_is_chosen(self):
        cfg = {'templates': self.CFG['templates']}
        self.assertEqual([self.start(k, cfg=cfg) for k in ('op1', 'op2', 'softjaw')], ['last1', 'last2', 'lastj'])
        self.assertEqual(self.start('op1', cfg={}), '')

    def test_a_jobs_own_choice_wins(self):
        rec = {'op_count': 2}
        self.assertEqual(self.start('op1', {'op1': 'mine'}, rec, True), 'mine')
        self.assertEqual(self.start('op1', {'op1': ''}, rec, True), '')        # built with none
        self.assertEqual(self.start('softjaw', {'softjaw': ''}, rec, True), '')
        self.assertEqual(self.start('op1', {'op1': 'parent'}, rec, True), 'parent')

    def test_op2_added_later_starts_with_the_default(self):
        self.assertEqual(self.start('softjaw', {'softjaw': ''}, {'op_count': 1}, True), 'defj')

    def test_new_from_job_without_operations_gets_the_default(self):
        self.assertEqual(self.start('op1', {'op1': ''}, {'op_count': 1}, False), 'def1')

    def test_parent_operations_are_never_the_last_used_template(self):
        self.assertEqual(self.start('op1', cfg={'templates': {'op1': 'parent'}}), '')
        self.assertEqual(D.last_templates({'op1': 'parent', 'op2': 'new', 'op3': ''}, self.CFG),
                         {'op1': 'last1', 'op2': 'new', 'op3': ''})


class LaterOpStarts(unittest.TestCase):
    CFG = {'defaults': {'op2_offset': 5}}
    M = {'wcs': {'op1': L.WCS_PALLET, 'op2': L.WCS_MODEL_TOP}}

    def test_op2_is_start_value(self):
        self.assertEqual(D.op_start(2, 'offset', {}, False, self.CFG), 5)

    def test_later_ops_use_their_own_offset(self):
        self.assertEqual(D.op_start(3, 'offset', {}, True, self.CFG), 3)          # G56
        self.assertEqual(D.op_start(6, 'offset', {}, False, self.CFG), 6)         # G59

    def test_wcs_starts_at_the_machines(self):
        for n in (2, 4):
            self.assertEqual(D.op_start(n, 'wcs', {}, False, self.CFG, self.M), L.WCS_MODEL_TOP)
        self.assertEqual(D.op_start(4, 'wcs', {}, True, self.CFG, self.M), L.WCS_MODEL_TOP)
        self.assertEqual(D.op_start(2, 'wcs', {'op2_wcs': None}, True, self.CFG, self.M), L.WCS_MODEL_TOP)  # no OP 2 yet
        # OP 2 of a job built before its WCS was saved: what it was built with.
        self.assertEqual(D.op_start(2, 'wcs', {'machine': 'm'}, True, self.CFG, self.M), L.WCS_PALLET)
        self.assertEqual(D.op_start(2, 'wcs', {'op2_wcs': L.WCS_PALLET}, True, self.CFG, self.M), L.WCS_PALLET)

    def test_saved_choice_wins(self):
        rec = {'op3_offset': 4, 'op3_wcs': L.WCS_PALLET}
        self.assertEqual(D.op_start(3, 'offset', rec, True, self.CFG), 4)
        self.assertEqual(D.op_start(3, 'wcs', rec, True, self.CFG), L.WCS_PALLET)
        self.assertEqual(D.op_start(3, 'offset', {'op3_offset': 1}, True, self.CFG), 2)   # G54 is OP 1's


class LaterOpTemplates(unittest.TestCase):
    """OP 3 and up have no template setting of their own, so they follow OP 2's."""
    LAST = {'templates': {'op1': 'a', 'op2': 'b', 'op3': 'c', 'softjaw': 's'}}

    def start(self, key, **defaults):
        return D.template_start(key, {}, {}, False, dict(self.LAST, defaults=defaults))

    def test_last_used_unless_changed(self):
        self.assertEqual([self.start(k) for k in ('op1', 'op2', 'op3', 'softjaw')], ['a', 'b', 'c', 's'])

    def test_none_means_none_everywhere(self):
        off = dict(op1_template='', op2_template='', softjaw_template='')
        self.assertEqual([self.start(k, **off) for k in ('op1', 'op2', 'op3', 'softjaw')], [''] * 4)

    def test_op3_does_not_take_op2s_own_template(self):
        self.assertEqual((self.start('op2', op2_template='x'), self.start('op3', op2_template='x')), ('x', ''))


if __name__ == '__main__':
    unittest.main()
