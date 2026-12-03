import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch

from platform_runtime import TourPlatform, handler_for
from tour_speech import SpeechInteraction


class LocalPlatformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.platform=Mock(scene={'meshes':{},'geometries':[]})
        cls.platform.status.return_value={'physics':'MuJoCo','api_configured':True}
        cls.platform.action.return_value={'ok':True}
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(cls.platform,8092))
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url=f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join()

    def test_foreign_site_cannot_control_robot(self):
        request=urllib.request.Request(self.url+'/api/action',data=b'{"action":"continue"}',
            headers={'Content-Type':'application/json','Origin':'https://unrelated.example'})
        with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(request)
        self.assertEqual(error.exception.code,403)

    def test_private_files_are_not_served(self):
        for path in ['/../runtime/deepseek_config.json','/vendor/three/../../../../runtime/deepseek_config.json']:
            with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(self.url+path)
            self.assertEqual(error.exception.code,403)

    def test_browser_action_reaches_controller(self):
        request=urllib.request.Request(self.url+'/api/action',data=b'{"action":"microphone","enabled":false}',
            headers={'Content-Type':'application/json','Origin':'http://127.0.0.1:8092'})
        self.assertTrue(json.load(urllib.request.urlopen(request))['ok'])
        self.platform.action.assert_called_with({'action':'microphone','enabled':False})

    def test_disabled_microphone_accepts_text_without_recording(self):
        interaction=SpeechInteraction(Mock(),Mock())
        try:
            interaction.microphone_enabled=False
            interaction.inputs.put('请解释一下逐层成型。')
            with patch('tour_speech.subprocess.Popen') as record, patch('tour_speech.atomic_json'):
                result=interaction._listen(interaction.generation)
            self.assertEqual(result,'请解释一下逐层成型。')
            record.assert_not_called()
        finally:interaction.close()


class RestartTests(unittest.TestCase):
    def test_restart_during_speech_returns_to_origin_and_discards_old_work(self):
        import mujoco
        import numpy as np
        from follow_sim import MODEL
        from guide_core import DeepSeek
        from llm_upper import GeneratedUpperBody
        from user_tour import TourDrive
        platform=TourPlatform.__new__(TourPlatform)
        platform.lock=threading.RLock();platform.run_id=0;platform.paused=False;platform.off_route=3
        drive=platform.drive=TourDrive(MODEL,[(0,0),(1,0),(2,0)],[],.4)
        platform.initial_qpos=drive.data.qpos.copy();platform.initial_ctrl=drive.data.ctrl.copy()
        platform.upper=GeneratedUpperBody(drive)
        with patch('tour_speech.threading.Thread.start'):
            interaction=platform.interaction=SpeechInteraction(DeepSeek('test-only'),platform.upper)
        try:
            interaction.station='P1';interaction.phase='speaking';interaction.narrated=True
            interaction.journal=[{'text':'上一轮讲解'}];interaction.conversation.histories={'P1':[{'role':'user','content':'旧问题'}]}
            player=Mock();player.poll.return_value=None;interaction.player=player
            token=interaction.generation
            drive.data.qpos[drive.qadr[0]]=3;drive.data.qvel[drive.dadr[0]]=1
            drive.data.time=30;drive.index=2;drive.distance=24.9
            drive.completed=['P1'];drive.holding={'id':'P2'};drive.ready=True;drive.halted=True
            mujoco.mj_forward(drive.model,drive.data)
            self.assertEqual(platform.action({'action':'restart'}),{'ok':True,'run_id':1})
            player.terminate.assert_called_once()
            self.assertTrue(platform.paused);self.assertEqual(drive.index,1)
            self.assertEqual(drive.distance,0);self.assertEqual(drive.completed,[])
            self.assertIsNone(drive.holding);self.assertFalse(drive.halted);self.assertFalse(drive.ready)
            np.testing.assert_array_equal(drive.data.qpos,platform.initial_qpos)
            np.testing.assert_array_equal(drive.data.qvel,0)
            np.testing.assert_array_equal(drive.data.ctrl,platform.initial_ctrl)
            self.assertEqual(interaction.journal,[]);self.assertEqual(interaction.conversation.histories,{})
            self.assertEqual(interaction.phase,'cruising');self.assertIsNone(interaction.station)
            with self.assertRaises(InterruptedError):interaction._check(token)
            self.assertFalse(interaction.finish_voice_input(token,'去下一站'))
            self.assertEqual(platform.reset_tour()['run_id'],2)
        finally:interaction.close()
