import tempfile
import unittest
from pathlib import Path
import optimizer

class Tests(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            p = home/'CLAUDE.md'; p.write_bytes(b'Existing rules\r\n')
            optimizer.install(home)
            before = p.read_bytes(); optimizer.install(home)
            self.assertEqual(before,p.read_bytes())
            self.assertEqual(len(list((home/'skills').glob('*/SKILL.md'))),8)
            optimizer.uninstall(home)
            self.assertTrue(p.read_bytes().startswith(b'Existing rules\r\n'))
            self.assertNotIn(optimizer.START.encode(),p.read_bytes())
    def test_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp); p=home/'skills/cco-project-init/SKILL.md'; p.parent.mkdir(parents=True); p.write_text('custom')
            with self.assertRaises(ValueError): optimizer.install(home)
            self.assertFalse((home/'CLAUDE.md').exists())
    def test_init_preserves(self):
        with tempfile.TemporaryDirectory() as tmp:
            project=Path(tmp); optimizer.init(project)
            p=project/'.ai/PROJECT_STATE.md'; p.write_text('custom'); optimizer.init(project)
            self.assertEqual(p.read_text(),'custom')

class InstallationSafetyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_dry_run_does_not_create_config_directory(self):
        home = self.root / "claude"
        optimizer.global_change(home, "install", dry_run=True)
        self.assertFalse(home.exists())

    def test_uninstall_preserves_identical_external_and_modified_skills(self):
        first, second = list(optimizer.skills())[:2]
        external = self.root / first
        external.parent.mkdir(parents=True)
        external.write_bytes(optimizer.skills()[first])
        rules = self.root / "CLAUDE.md"
        rules.write_bytes(b"Custom instructions\r\n")
        optimizer.install(self.root)
        edited = self.root / second
        edited.write_text("Edited by user", encoding="utf-8")
        optimizer.uninstall(self.root)
        self.assertEqual(external.read_bytes(), optimizer.skills()[first])
        self.assertEqual(edited.read_text(encoding="utf-8"), "Edited by user")
        self.assertEqual(rules.read_bytes(), b"Custom instructions\r\n")

    def test_upgrade_owned_skill_and_restore_prior_asset(self):
        from unittest.mock import patch

        optimizer.install(self.root)
        assets = optimizer.skills()
        name = next(iter(assets))
        replacement = {**assets, name: assets[name] + b"\nNew instructions\n"}
        with patch.object(optimizer, "skills", return_value=replacement):
            optimizer.global_change(self.root, "update")
            self.assertEqual((self.root / name).read_bytes(), replacement[name])
            backup = next((self.root / ".cco/backups").glob("*-update.json"))
            optimizer.global_change(self.root, "restore", source=backup)
        self.assertEqual((self.root / name).read_bytes(), assets[name])
        self.assertTrue(optimizer.report(self.root))

    def test_backup_restore_preserves_current_settings_and_rules(self):
        settings = self.root / "settings.json"
        settings.write_bytes(optimizer.json_bytes({
            "model": "opus", "env": {"A": "old", "B": "saved"},
        }))
        optimizer.install(self.root)
        optimizer.global_change(self.root, "backup")
        backup = next((self.root / ".cco/backups").glob("*-backup.json"))
        optimizer.uninstall(self.root)
        rules = self.root / "CLAUDE.md"
        rules.write_bytes(b"New user text\r\n")
        settings.write_bytes(optimizer.json_bytes({"model": "sonnet", "env": {"A": "new"}}))
        optimizer.global_change(self.root, "restore", source=backup)
        self.assertEqual(optimizer.settings_object(settings.read_bytes()), {
            "model": "sonnet", "env": {"A": "new", "B": "saved"},
        })
        self.assertTrue(optimizer.report(self.root))
        optimizer.uninstall(self.root)
        self.assertEqual(rules.read_bytes(), b"New user text\r\n")

    def test_corrupt_backup_is_rejected(self):
        import json

        optimizer.install(self.root)
        optimizer.global_change(self.root, "backup")
        backup = next((self.root / ".cco/backups").glob("*-backup.json"))
        payload = json.loads(backup.read_bytes())
        payload["files"]["CLAUDE.md"]["sha256"] = "invalid"
        backup.write_bytes(optimizer.json_bytes(payload))
        original = (self.root / "CLAUDE.md").read_bytes()
        with self.assertRaisesRegex(ValueError, "checksum"):
            optimizer.global_change(self.root, "restore", source=backup)
        self.assertEqual((self.root / "CLAUDE.md").read_bytes(), original)

    def test_recovers_interrupted_transaction_before_next_command(self):
        old = b"Existing rules\r\n"
        attempted = b"Partial install"
        rules = self.root / "CLAUDE.md"
        rules.write_bytes(attempted)
        journal = self.root / optimizer.JOURNAL
        journal.parent.mkdir()
        journal.write_bytes(optimizer.json_bytes({
            "before": optimizer.snapshot({"CLAUDE.md": old}),
            "after": optimizer.snapshot({"CLAUDE.md": attempted}),
        }))
        optimizer.install(self.root)
        self.assertTrue(rules.read_bytes().startswith(old))
        self.assertFalse(journal.exists())

    def test_rolls_back_when_a_write_fails(self):
        from unittest.mock import patch

        original = b"Original rules"
        (self.root / "CLAUDE.md").write_bytes(original)
        write = optimizer.atomic

        def failing_write(path, value):
            if path.name == "SKILL.md":
                raise OSError("write failed")
            write(path, value)

        with patch.object(optimizer, "atomic", side_effect=failing_write):
            with self.assertRaisesRegex(OSError, "write failed"):
                optimizer.install(self.root)
        self.assertEqual((self.root / "CLAUDE.md").read_bytes(), original)
        self.assertFalse((self.root / optimizer.JOURNAL).exists())

    def test_config_scope_rejects_symlink_parent(self):
        destination = self.root / "destination"
        destination.mkdir()
        home = self.root / "home"
        home.mkdir()
        try:
            (home / "skills").symlink_to(destination, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"Symlink creation unavailable: {error}")
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            optimizer.install(home)
        self.assertEqual(list(destination.iterdir()), [])
        self.assertFalse((home / "CLAUDE.md").exists())

    def test_project_init_preserves_custom_config_and_existing_rules(self):
        memory = self.root / ".ai"
        memory.mkdir()
        config = memory / "config.json"
        config.write_bytes(b'{"notes":"mine"}')
        rules = self.root / "CLAUDE.md"
        rules.write_bytes(b"Project instructions\r\n")
        optimizer.init(self.root)
        first_run = rules.read_bytes()
        optimizer.init(self.root)
        self.assertEqual(rules.read_bytes(), first_run)
        self.assertTrue(first_run.startswith(b"Project instructions\r\n"))
        self.assertEqual(config.read_bytes(), b'{"notes":"mine"}')
