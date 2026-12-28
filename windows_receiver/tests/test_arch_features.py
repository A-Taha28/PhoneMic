"""Unit tests for dynamic firewall, IPC control socket, X11/Wayland hotkeys, pw-loopback/RNNoise, and soft_colors removal."""
import ast
import os
import sys
import tempfile
import unittest

import _path  # noqa: F401

from phonemic import firewall, hotkeys, ipc, virtual_mic

try:
    from phonemic import config, settings_meta as sm
except ImportError:
    config = None
    sm = None


class TestSoftColorsRemoved(unittest.TestCase):
    def test_soft_colors_removed_from_defaults_and_registry(self):
        if config is not None and sm is not None:
            self.assertNotIn("soft_colors", config.DEFAULTS["app"])
            self.assertNotIn("app.soft_colors", sm.BY_KEY)
        else:
            base = os.path.join(os.path.dirname(__file__), "..", "phonemic")
            for fn in ("config.py", "settings_meta.py", "widgets.py", "bindings.py", "gui.py"):
                with open(os.path.join(base, fn), "r", encoding="utf-8") as f:
                    src = f.read()
                self.assertNotIn("soft_colors", src, fn)
                self.assertNotIn("SOFT_COLORS", src, fn)
                ast.parse(src, filename=fn)


class TestDynamicFirewall(unittest.TestCase):
    def test_firewalld_dynamic_vs_permanent_commands(self):
        dyn_open = firewall.build_firewalld_commands(5001, "open", dynamic=True)
        self.assertEqual(dyn_open, [["firewall-cmd", "--add-port=5001/udp", "--add-port=5001/tcp"]])
        dyn_close = firewall.build_firewalld_commands(5001, "close", dynamic=True)
        self.assertEqual(dyn_close, [["firewall-cmd", "--remove-port=5001/udp", "--remove-port=5001/tcp"]])
        perm_open = firewall.build_firewalld_commands(5001, "open", dynamic=False)
        self.assertIn("--permanent", perm_open[0])
        self.assertEqual(perm_open[1], ["firewall-cmd", "--reload"])

    def test_ufw_dynamic_tags_and_permanent_protection(self):
        dyn_open = firewall.build_ufw_commands(5001, "open", dynamic=True)
        self.assertEqual(dyn_open[0], ["ufw", "allow", "5001/udp", "comment", firewall.DYNAMIC_TAG])
        status_dyn = (
            "Status: active\n"
            "5001/udp                   ALLOW       Anywhere                   # PhoneMic-dynamic\n"
            "5001/tcp                   ALLOW       Anywhere                   # PhoneMic-dynamic\n"
        )
        self.assertEqual(firewall.parse_ufw_port_state(status_dyn, 5001), (True, True, True))
        status_perm = (
            "Status: active\n"
            "5001/udp                   ALLOW       Anywhere\n"
            "5001/tcp                   ALLOW       Anywhere\n"
        )
        self.assertEqual(firewall.parse_ufw_port_state(status_perm, 5001), (True, True, False))
        self.assertEqual(firewall.parse_ufw_port_state("Status: inactive\n", 5001), (False, False, False))

    def test_windows_dynamic_uses_separate_rule_names(self):
        dyn = firewall.build_windows_netsh_commands(5001, "open", dynamic=True)
        self.assertTrue(any("PhoneMic Dynamic (UDP 5001)" in c for c in dyn))
        self.assertFalse(any("PhoneMic Receiver (UDP 5001)" in c for c in dyn))
        close = firewall.build_windows_netsh_commands(5001, "close", dynamic=True)
        self.assertTrue(all("delete rule" in c for c in close))

    def test_port_validation(self):
        with self.assertRaises(ValueError):
            firewall.validate_port(0)
        with self.assertRaises(ValueError):
            firewall.validate_port(70000)

    def test_session_manager_tracks_and_closes_only_owned_ports(self):
        events = []

        def fake_open(port, dynamic=True, interactive=False):
            events.append(("open", port, dynamic, interactive))
            # Simulate port 5005 already permanently open (changed=False)
            if port == 5005:
                return firewall.FirewallResult(True, "ufw", False, "already perm", changed=False)
            return firewall.FirewallResult(True, "firewalld", dynamic, "opened", changed=True)

        def fake_close(port, dynamic=True, interactive=False):
            events.append(("close", port, dynamic, interactive))
            return firewall.FirewallResult(True, "firewalld", dynamic, "closed", changed=True)

        mgr = firewall.FirewallSessionManager(opener=fake_open, closer=fake_close)
        # Always-open skips dynamic open
        mgr.on_start(5001, always_open=True)
        self.assertEqual(mgr.active_dynamic_ports(), [])
        # Already permanent port is not tracked for removal
        mgr.on_start(5005, always_open=False)
        self.assertEqual(mgr.active_dynamic_ports(), [])
        # Dynamic open is tracked and closed on exit
        mgr.on_start(5001, always_open=False)
        self.assertEqual(mgr.active_dynamic_ports(), [5001])
        mgr.on_port_changed(5001, 5010, always_open=False)
        self.assertEqual(mgr.active_dynamic_ports(), [5010])
        mgr.on_exit()
        self.assertEqual(mgr.active_dynamic_ports(), [])
        self.assertIn(("close", 5001, True, False), events)
        self.assertIn(("close", 5010, True, False), events)
        self.assertNotIn(("close", 5005, True, False), events)

    def test_always_open_config_and_metadata(self):
        if config is not None and sm is not None:
            self.assertIs(config.DEFAULTS["network"]["firewall_always_open"], False)
            self.assertIn("network.firewall_always_open", sm.BY_KEY)
        else:
            base = os.path.join(os.path.dirname(__file__), "..", "phonemic")
            with open(os.path.join(base, "config.py"), "r", encoding="utf-8") as f:
                self.assertIn('"firewall_always_open": False', f.read())
            with open(os.path.join(base, "settings_meta.py"), "r", encoding="utf-8") as f:
                self.assertIn('"network.firewall_always_open"', f.read())


class TestIpcSocket(unittest.TestCase):
    def test_ipc_roundtrip_and_allowlist(self):
        if not ipc.is_supported():
            self.skipTest("AF_UNIX not supported")
        received = []

        def handler(verb):
            received.append(verb)
            if verb == "status":
                return {"state": "waiting", "muted": False}
            return {"command": verb}

        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "pm.sock")
            srv = ipc.IpcServer(handler, socket_path=sock_path)
            self.assertTrue(srv.start())
            try:
                ok, resp = ipc.send_command("status", socket_path=sock_path)
                self.assertTrue(ok)
                self.assertEqual(resp["state"], "waiting")
                ok2, resp2 = ipc.send_command("toggle-mute", socket_path=sock_path)
                self.assertTrue(ok2)
                self.assertEqual(resp2["command"], "toggle-mute")
                ok_bad, _ = ipc.send_command("rm -rf /", socket_path=sock_path)
                self.assertFalse(ok_bad)
                self.assertEqual(received, ["status", "toggle-mute"])
                mode = os.stat(sock_path).st_mode & 0o777
                self.assertEqual(mode, 0o600)
            finally:
                srv.stop()
            self.assertFalse(os.path.exists(sock_path))


class TestLinuxHotkeysAndVirtualMic(unittest.TestCase):
    def test_wayland_detection_and_summary(self):
        self.assertTrue(hotkeys.is_wayland_session({"WAYLAND_DISPLAY": "wayland-1"}))
        self.assertTrue(hotkeys.is_wayland_session({"XDG_SESSION_TYPE": "wayland"}))
        self.assertFalse(hotkeys.is_wayland_session({"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}))
        self.assertIn(0x4D, hotkeys.VK_TO_X11_KEYSYM)  # 'm'

    def test_hotkey_service_calls_begin_poll_and_close(self):
        calls = []

        class FakeBackend:
            available = True
            name = "fake"

            def begin_poll(self):
                calls.append("begin_poll")

            def down(self, vk):
                return False

            def close(self):
                calls.append("close")

        svc = hotkeys.HotkeyService(lambda _a: None, lambda _a, _d: None, backend=FakeBackend())
        svc.poll_once()
        svc.shutdown()
        self.assertIn("begin_poll", calls)
        self.assertIn("close", calls)

    def test_pw_loopback_command_and_rnnoise_conf(self):
        cmd = virtual_mic.build_pw_loopback_command(channels=2)
        self.assertEqual(cmd[0], "pw-loopback")
        joined = " ".join(cmd)
        self.assertIn("media.class=Audio/Sink", joined)
        self.assertIn("media.class=Audio/Source", joined)
        self.assertIn("audio.position=[FL FR]", joined)
        conf = virtual_mic.build_rnnoise_filter_chain_conf("/usr/lib/ladspa/librnnoise_ladspa.so", vad_threshold=55)
        self.assertIn("libpipewire-module-filter-chain", conf)
        self.assertIn("noise_suppressor_stereo", conf)
        self.assertIn("55.0", conf)
        self.assertEqual(
            virtual_mic.find_rnnoise_ladspa(exists_fn=lambda p: p.endswith("librnnoise_ladspa.so") and "/usr/lib/" in p),
            "/usr/lib/ladspa/librnnoise_ladspa.so",
        )

    def test_pactl_virtual_mic_args_no_remix(self):
        sink_args = virtual_mic.build_pactl_null_sink_args(channels=2)
        self.assertIn("channels=2", sink_args)
        self.assertIn("channel_map=front-left,front-right", sink_args)
        src_args = virtual_mic.build_pactl_remap_source_args(channels=2)
        self.assertIn("channels=2", src_args)
        self.assertIn("master_channel_map=front-left,front-right", src_args)
        self.assertIn("channel_map=front-left,front-right", src_args)
        self.assertIn("remix=no", src_args)
        mono_src = virtual_mic.build_pactl_remap_source_args(channels=1)
        self.assertIn("channels=1", mono_src)
        self.assertIn("channel_map=mono", mono_src)
        self.assertIn("remix=no", mono_src)


if __name__ == "__main__":
    unittest.main()
