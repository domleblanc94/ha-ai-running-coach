"""Release candidate spelling is identical across Python/app/image metadata."""
import importlib.util
from pathlib import Path
import re
import unittest

spec=importlib.util.spec_from_file_location('release_version',Path(__file__).resolve().parents[1]/'scripts'/'release_version.py')
release=importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseVersionTests(unittest.TestCase):
    def test_stable_pep440_rc_and_bounded_legacy_prerelease(self):
        for value in ('1.7.0','2.0.0rc1','2.0.0rc12','0.0.0','2.0.0-rc.1','2.0.0-beta1'):
            self.assertEqual(release.validate_version(value),value)

    def test_breaking_candidate_metadata_requires_manual_update(self):
        config = (Path(__file__).resolve().parents[1] / 'ai_running_coach' / 'config.yaml').read_text()
        version = re.search(r'^version: "([^"]+)"$', config, re.MULTILINE).group(1)
        self.assertEqual(release.validate_version(version), '2.0.0rc6')
        self.assertRegex(config, r'(?m)^stage: experimental$')
        breaking = re.search(r'(?m)^breaking_versions:\n((?:[ \t]+[^\n]*\n)+)', config).group(1)
        self.assertIn(version, re.findall(r'- "([^"]+)"', breaking))
        self.assertIn('2.0.0rc1', re.findall(r'- "([^"]+)"', breaking))
        self.assertIn('2.0.0rc2', re.findall(r'- "([^"]+)"', breaking))
        for candidate in ('2.0.0rc3', '2.0.0rc4', '2.0.0rc5', '2.0.0rc6'):
            self.assertIn(candidate, re.findall(r'- "([^"]+)"', breaking))

    def test_malformed_and_unbounded_versions_are_rejected(self):
        for value in ('v2.0.0','2.0','2.0.0rc0','2.0.0rc01','2.0.0RC1','2.0.0rc10000','01.0.0',
                      '2.0.0+local','2.0.0;echo x','2.0.0\n','2.0.0-','2.0.0-'+'x'*33,True,None):
            with self.subTest(value=value),self.assertRaises(ValueError):
                release.validate_version(value)


if __name__=='__main__':
    unittest.main()
