"""Exercise the unofficial GUI features without loading Kodi itself."""
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock
import xml.etree.ElementTree as ET

from test_cast_playback import ROOT, load_module


class UnofficialVariantTests(unittest.TestCase):
    def test_view_settings_remain_opt_in_and_have_distinct_content_modes(self):
        root = ET.parse(ROOT.parents[1] / 'settings.xml')
        settings = {setting.get('id'): setting for setting in root.findall('.//setting')}
        self.assertIn('kodion.view.override', settings.keys())
        self.assertEqual(settings['kodion.view.override'].findtext('default'), 'false')
        for content in ('default', 'episodes'):
            setting = settings['kodion.view.' + content]
            self.assertEqual(setting.findtext('default'), '55')
            self.assertEqual(setting.get('parent'), 'kodion.view.override')

    def test_view_manager_applies_episode_view_and_restores_sort(self):
        path = 'kodion/ui/xbmc/view_manager.py'
        self.assertTrue((ROOT / path).is_file(), 'unofficial view manager missing')
        constants = ModuleType('variant.kodion.constants')
        vars(constants).update(
            CONTENT=SimpleNamespace(LIST_CONTENT='default', VIDEO_CONTENT='episodes'),
            SORT=SimpleNamespace(SORT_ID_MAPPING={'Title': 1}, SORT_DIR={'Descending': 'descending'}),
        )
        compat = ModuleType('variant.kodion.compatibility')
        vars(compat)['xbmc'] = SimpleNamespace(getCondVisibility=lambda condition:
                                              not condition.startswith('Container.SortDirection'))
        module = load_module(path, 'variant.kodion.ui.xbmc.view_manager', {
            constants.__name__: constants, compat.__name__: compat,
        })
        context = Mock()
        settings = context.get_settings.return_value
        settings.get_int.side_effect = lambda key, default=None: {
            'kodion.view.default': 55, 'kodion.view.episodes': 58,
        }.get(key, default)
        view = module.ViewManager(context)
        view.set_view_mode('episodes')
        view.apply_view_mode(context)
        view.apply_sort_method(context, sort_method='Title', sort_dir='Descending')
        self.assertEqual([call.args[0] for call in context.execute.call_args_list], [
            'Container.SetViewMode(58)', 'Container.SetSortMethod(1)', 'Container.SetSortDirection',
        ])
