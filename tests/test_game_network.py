"""Only synthetic log lines. No device or network access."""

import shlex
import shutil
import subprocess
import unittest
from unittest.mock import Mock, patch

from tools.observe_game_network import HOST, PACKAGE, observe, remote_command, summarize

SAMPLE = "1700000000.123 v0671_player/example "
UID = f"package:{PACKAGE} uid:10235"


class GameNetworkTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("sed"), "Requires POSIX sed for Android filter test")
    def test_device_projection_discards_payloads_and_other_apps(self):
        prefix = "1700000000.123  555  556 I Unity   : "
        url = f"https://{HOST}/v0671_player/example"
        lines = [
            f"{prefix}Game request: {url}",
            f'{prefix}Game request ({url}) response (code 200): {{"name":"private"}}',
            f"{prefix}Game request: {url}?value=private",
            f"{prefix}Game request: {url}/private",
            f"{prefix}Game request: {url.replace(HOST, HOST + '.invalid')}",
            f"{prefix.replace('555', '557')}Game request: {url}",
            f'{prefix}Message: {{"nested":"{url}"}}',
        ]
        args = shlex.split(remote_command("10235", "555").rsplit("|", 1)[1])
        self.assertEqual(args[:2], ["sed", "-nE"])
        result = subprocess.check_output(args, input="\n".join(lines) + "\n", text=True)
        self.assertEqual(result.splitlines(), [SAMPLE, SAMPLE + "200"])

    def test_counts_are_independent_and_private_routes_are_omitted(self):
        data = summarize(
            [
                SAMPLE,
                SAMPLE + "200",
                SAMPLE + "503",
                "1700000000.999 v0671_login/getServerTime 200",
                "1700000000.999 v0671_login/signIn 200",
                "1700000000.999 v0671_purchases/purchase 200",
            ]
        )
        self.assertEqual(
            data["paths"],
            {
                "v0671_player/example": dict(requests=1, responses={"200": 1, "503": 1}),
                "v0671_login/getServerTime": dict(requests=0, responses={"200": 1}),
            },
        )
        self.assertEqual(summarize([])["paths"], {})
        with self.assertRaisesRegex(ValueError, "Unexpected diagnostic format"):
            summarize([SAMPLE + "200 private"])

    @patch("tools.observe_game_network.time.sleep")
    def test_watch_uses_device_time_uid_and_pid(self, sleep):
        read = Mock(side_effect=[UID, "555", "1700000000.111", SAMPLE + "\n", UID, "555"])
        self.assertTrue(observe(read, 3)["paths"])
        sleep.assert_called_once_with(3)
        command = read.call_args_list[3].args[0]
        self.assertIn("--uid=10235 --pid=555", command)
        self.assertIn("-d -t 1700000000.111", command)
        self.assertIn("-s Unity:I", command)

    def test_unstable_or_ambiguous_process_fails(self):
        for inputs in ([UID, "555 556"], [UID, "555", SAMPLE, UID, "557"], [UID + "0!", "555"]):
            with self.assertRaises(ValueError):
                observe(Mock(side_effect=inputs))
        with self.assertRaises(ValueError):
            remote_command("1", "2", "123.000; echo test")
