"""Fork release metadata describes the candidate and preserves release history."""
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]


class ReleaseMetadataTests(unittest.TestCase):
    def test_fork_has_its_own_higher_stable_version(self):
        addon = ET.parse(ROOT / 'addon.xml').getroot()
        self.assertEqual(addon.get('id'), 'plugin.video.youtube')
        self.assertEqual(addon.get('version'), '7.4.4.4')
        self.assertGreater(tuple(map(int, addon.attrib['version'].split('.'))), (7, 4, 4, 3))

    def test_candidate_notes_separate_upstream_variant_and_fork_feature(self):
        notes = (ROOT / 'changelog.txt').read_text()
        current = notes.split('## v7.4.4.2\n', 1)[0]
        self.assertTrue(current.startswith('## v7.4.4.4\n'))
        upstream, fork = current.split('### Fork\n', 1)
        self.assertIn('### Upstream\n', upstream)
        self.assertIn('7.4.4+unofficial.1', upstream)
        self.assertIn('SponsorBlock', fork)
        self.assertIn('CC BY-NC-SA 4.0', fork)

    def test_release_notes_describe_profile_routing_and_retained_vr_auth(self):
        notes = (ROOT / 'changelog.txt').read_text()
        previous = notes.split('## v7.4.4.2\n', 1)[1].split('## v7.4.4\n', 1)[0]
        self.assertIn('preferred video stream as default', previous)
        self.assertIn('TubeCast', previous)
        self.assertIn('profile', previous)
        self.assertIn('Android VR', previous)
        self.assertIn('authentication', previous)


if __name__ == '__main__':
    unittest.main()
