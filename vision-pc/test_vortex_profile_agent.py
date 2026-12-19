"""Exercise the PC helper offline. Do not open a browser or use a real login."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
import vortex_profile_agent as agent


class BrowserAgentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(agent, 'ROOT', self.root))
        self.exchange = self.enterContext(patch.object(agent, 'exchange'))

    def test_poll_validates_provider_and_original_post(self):
        post = 'https://www.instagram.com/reel/Abc/'
        task = {'task':'no-login', 'post':post, 'provider':'instagram'}
        with patch.object(agent, 'resolve', return_value='https://scontent.cdninstagram.com/o/video.mp4') as resolve:
            for invalid in [dict(task, provider='facebook'), dict(task, post=post+'?redirect=elsewhere'),
                            dict(task, post='https://www.instagram.com/accounts/login/')]:
                self.exchange.return_value = invalid
                agent.work('instagram', self.root, 'pair')
            resolve.assert_not_called()
            self.exchange.return_value = task
            agent.work('instagram', self.root, 'pair')
            resolve.assert_called_once_with(self.root, 'instagram', post)
            self.assertEqual(self.exchange.call_args, call('result', 'pair', task='no-login', url=resolve.return_value))
            resolve.side_effect = RuntimeError('private failure detail')
            agent.work('instagram', self.root, 'pair')
            self.assertEqual(self.exchange.call_args, call('result', 'pair', task='no-login', error='unavailable'))

    def test_unwritable_pair_revokes_new_key(self):
        self.exchange.side_effect = [{'provider':'facebook','account':'example'}, {'secret':'new'}, {}]
        with patch.object(agent, 'login'), patch.object(agent, 'protect', side_effect=OSError()), \
             patch('getpass.getpass', return_value='code'), patch('builtins.input', return_value='YES'), patch('builtins.print'):
            with self.assertRaises(OSError):
                agent.pair()
        self.assertEqual(self.exchange.call_args, call('disconnect', 'new'))
        self.assertFalse(agent.location('facebook').exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows user credential protection')
    def test_windows_pair_read_and_remove(self):
        secret = 'fixture-poll-only-secret'
        self.exchange.side_effect = [{'provider':'facebook','account':'example'}, {'secret':secret}, {}]
        with patch.object(agent, 'login', side_effect=lambda p, _: p.mkdir()), \
             patch('getpass.getpass', return_value='code'), patch('builtins.input', return_value='YES'), patch('builtins.print'):
            self.assertTrue(agent.pair())
        file = agent.location('facebook')
        self.assertNotIn(secret.encode(), file.read_bytes())
        profile, value = agent.read_pair('facebook')
        self.assertEqual(value, secret)
        self.assertTrue(profile.is_dir())
        agent.forget('facebook')
        self.assertFalse(profile.exists() or file.exists())
