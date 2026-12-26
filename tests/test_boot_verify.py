import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / 'overlay/usr/lib/omarchy-aurora/boot'

CTXR_COMPAT = b'apple,j714s\0apple,t6050\0apple,arm-platform\0'
LEGACY_COMPAT = b'apple,j314s\0apple,t6000\0apple,arm-platform\0'


class BootUpdateVerifyTests(unittest.TestCase):
    def run_verify(self, m1n1_file, *, compatible=LEGACY_COMPAT, monitor_free=True,
                   installed=None, held=None):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            fake_bin = base / 'bin'
            fake_bin.mkdir()
            fake_id = fake_bin / 'id'
            fake_id.write_text('#!/bin/sh\necho 0\n')
            fake_id.chmod(0o755)
            esp = base / 'esp'
            (esp / 'EFI/BOOT').mkdir(parents=True)
            (esp / 'EFI/Linux').mkdir(parents=True)
            (esp / 'm1n1').mkdir(parents=True)
            limine_efi = base / 'BOOTAA64.EFI'
            limine_efi.write_bytes(b'LIMINE')
            (esp / 'EFI/BOOT/BOOTAA64.EFI').write_bytes(b'LIMINE')
            (esp / 'EFI/Linux/omarchy_linux-aurora.efi').write_bytes(b'UKI')
            if held:
                (base / 'uname').write_bytes(held.encode())
                subprocess.run(['objcopy', '--add-section', f'.uname={base / "uname"}',
                                '--set-section-flags', '.uname=alloc,readonly,data', shutil.which('true'),
                                str(esp / 'EFI/Linux/omarchy_linux-aurora.efi')], check=True)
            fake_pacman = fake_bin / 'pacman'
            fake_pacman.write_text('#!/bin/sh\n[ "$*" = "-Qlq linux-aurora" ] || exit 2\n' + (
                f'echo /usr/lib/modules/{installed}/\necho /usr/lib/modules/{installed}/pkgbase\n'
                if installed else 'exit 1\n'))
            fake_pacman.chmod(0o755)
            (esp / 'limine.conf').write_text('  path: boot():/EFI/Linux/omarchy_linux-aurora.efi\n')
            if isinstance(m1n1_file, dict):
                for fname, data in m1n1_file.items():
                    (esp / 'm1n1' / fname).write_bytes(data)
            elif m1n1_file is not None:
                (esp / 'm1n1' / m1n1_file).write_bytes(b'STAGE2')
            gate = base / 'limine.enabled'
            gate.write_text('')
            limine_default = base / 'default-limine'
            limine_default.write_text('KERNEL_CMDLINE[default]="root=UUID=1234 rw rootflags=subvol=root"\n')
            compat_path = base / 'compatible'
            if compatible is not None:
                compat_path.write_bytes(compatible)
            marker_path = base / 'monitor-free'
            if monitor_free:
                marker_path.write_text('')
            env = dict(
                os.environ,
                PATH=f'{fake_bin}{os.pathsep}{os.environ["PATH"]}',
                OMARCHY_AURORA_ESP=str(esp),
                OMARCHY_AURORA_LIMINE_GATE=str(gate),
                OMARCHY_AURORA_LIMINE_DEFAULT=str(limine_default),
                OMARCHY_AURORA_LIMINE_EFI=str(limine_efi),
                OMARCHY_AURORA_GRUB_CFG=str(base / 'no-grub.cfg'),
                OMARCHY_AURORA_BUILDING=str(base / 'no-building'),
                AURORA_MONITOR_FREE_MARKER=str(marker_path),
                AURORA_DEVICE_TREE_COMPATIBLE=str(compat_path),
            )
            return subprocess.run(['bash', str(BOOT), 'update-verify'], capture_output=True, text=True, env=env)

    def test_ctxr_install_accepts_boot_ctxr_bin_without_boot_bin(self):
        result = self.run_verify('boot-ctxr.bin', compatible=CTXR_COMPAT, monitor_free=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ctxr_install_rejects_missing_or_empty_boot_ctxr_bin_even_with_boot_bin(self):
        result = self.run_verify('boot.bin', compatible=CTXR_COMPAT, monitor_free=True)
        self.assertNotEqual(result.returncode, 0)
        result = self.run_verify({'boot.bin': b'STAGE2', 'boot-ctxr.bin': b''},
                                 compatible=CTXR_COMPAT, monitor_free=True)
        self.assertNotEqual(result.returncode, 0)

    def test_legacy_install_accepts_boot_bin_and_rejects_unused_ctxr_only(self):
        result = self.run_verify('boot.bin', compatible=LEGACY_COMPAT, monitor_free=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_verify('boot-ctxr.bin', compatible=LEGACY_COMPAT, monitor_free=True)
        self.assertNotEqual(result.returncode, 0)

    def test_ctxr_board_without_monitor_free_marker_requires_boot_bin(self):
        result = self.run_verify('boot.bin', compatible=CTXR_COMPAT, monitor_free=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_verify('boot-ctxr.bin', compatible=CTXR_COMPAT, monitor_free=False)
        self.assertNotEqual(result.returncode, 0)

    def test_fails_when_neither_m1n1_stage2_exists(self):
        self.assertNotEqual(self.run_verify(None, compatible=CTXR_COMPAT, monitor_free=True).returncode, 0)
        self.assertNotEqual(self.run_verify(None, compatible=LEGACY_COMPAT, monitor_free=True).returncode, 0)

    @unittest.skipUnless(shutil.which('objcopy'), 'needs objcopy')
    def test_a_start_file_that_still_holds_the_replaced_kernel_fails(self):
        old, new = '7.3.0-1-99-ARCH', '7.3.0-1-100-ARCH'
        result = self.run_verify('boot.bin', installed=new, held=old)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f'still holds kernel {old}, but {new} is installed', result.stderr)
        self.assertIn('sudo limine-update', result.stderr)

    @unittest.skipUnless(shutil.which('objcopy'), 'needs objcopy')
    def test_no_room_for_a_temporary_file_does_not_fail_the_update(self):
        with patch.dict(os.environ, TMPDIR='/nonexistent'):
            result = self.run_verify('boot.bin', installed='7.3.0-1-100-ARCH', held='7.3.0-1-100-ARCH')
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which('objcopy'), 'needs objcopy')
    def test_the_installed_kernel_or_an_unknown_release_passes(self):
        for installed, held in (('7.3.0-1-100-ARCH', '7.3.0-1-100-ARCH'), (None, '7.3.0-1-99-ARCH'),
                                ('7.3.0-1-100-ARCH', None)):
            with self.subTest(installed=installed, held=held):
                result = self.run_verify('boot.bin', installed=installed, held=held)
                self.assertEqual((result.returncode, result.stderr), (0, ''))


if __name__ == '__main__':
    unittest.main()
