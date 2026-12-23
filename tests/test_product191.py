"""Public build checks use the current package version, including mixed-version guides."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from tools.product19 import ROOT, check_guides, validate


class Guides(unittest.TestCase):
    def setUp(self):
        self.version=json.loads((ROOT/'vscode/package.json').read_text())['version']
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        for k in ('README.md','vscode/README.md','docs/public/demo.md','docs/public/release.md','docs/public/offline.md'):
            (self.base/k).parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(ROOT/k,self.base/k)

    def test_current_and_history(self):
        self.assertEqual(validate(),self.version)
        (self.base/'docs/public/experiments.md').write_text('code --install-extension qagent-local-0.1.0.vsix')
        check_guides(self.base,self.version)

    def test_mixed_version(self):
        for name in ('demo','offline'):
            p=self.base/f'docs/public/{name}.md'
            original=p.read_text()
            p.write_text(original+'\ncode --install-extension qagent-local-0.1.0.vsix')
            with self.assertRaisesRegex(ValueError,'버전'):check_guides(self.base,self.version)
            p.write_text(original.replace('--install-extension','--install-extension other.vsix '))
            with self.assertRaisesRegex(ValueError,'명령'):check_guides(self.base,self.version)
            p.write_text(original)

    def test_missing_grant_instructions(self):
        p=self.base/'vscode/README.md'
        p.write_text(p.read_text().replace('QAGENT_ALLOW_MODEL_EXECUTION',''))
        with self.assertRaisesRegex(ValueError,'권한'):check_guides(self.base,self.version)
