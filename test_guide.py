import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

from follow_sim import AstribotDrive, GestureController, guide_permission
from guide_core import (DeepSeek, atomic_json, departure_requested, fresh_json,
                        load_stations, validate_reply)


class GuideTests(unittest.TestCase):
    def test_knowledge_style_history_and_action_validation(self):
        station = load_stations()[0]
        prior = [{'role': 'user', 'content': '你用什么相机？'}, {'role': 'assistant', 'content': '电脑摄像头。'}]
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'segments': [
            {'speech': '我只能说明当前资料中的内容。', 'gesture': 'drive_forward'},
            {'speech': '您好。', 'gesture': 'wave'}]})}}]}
        with patch.object(DeepSeek, 'post') as post:
            post.return_value.json.return_value = response
            result = DeepSeek('test-only').answer(station, '专业深入', prior, '原理是什么？')
            request = post.call_args.kwargs['json']
        self.assertIn(station['knowledge'], request['messages'][0]['content'])
        self.assertIn('保留技术细节', request['messages'][0]['content'])
        self.assertEqual(request['messages'][1:3], prior)
        self.assertEqual(result[0]['gesture'], 'none')
        self.assertEqual(result[1]['gesture'], 'wave')
        self.assertEqual(prior[-1]['content'], '电脑摄像头。')

    def test_bad_responses_are_not_executed(self):
        for content in ['', '{}', '{"segments":[]}', '{"segments":[{"speech":""}]}', '{"segments":[{}]}']:
            with self.assertRaises((ValueError, TypeError)):
                validate_reply(content, ['nod'])
        self.assertEqual(validate_reply('{"segments":[{"speech":"你好","gesture":"point_right"}]}', ['nod'])[0]['gesture'], 'none')

    def test_only_explicit_departure(self):
        self.assertTrue(departure_requested('没有问题了，去下一站吧。'))
        for text in ['没有问题了吗？', '不要继续吧', '继续讲解吧', '如果我说继续吧会怎么样', '']:
            self.assertFalse(departure_requested(text))

    def test_guide_heartbeat_interlocks_motion(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'command.json'
            self.assertFalse(guide_permission(path)[0])
            for phase, busy, permitted in [('guiding', False, False), ('cruising', True, False),
                                           ('cruising', False, True), ('finished', False, False)]:
                atomic_json(path, {'updated_at_unix': time.time(), 'phase': phase, 'busy': busy})
                self.assertEqual(guide_permission(path)[0], permitted)
            atomic_json(path, {'updated_at_unix': time.time()-1, 'phase': 'cruising', 'busy': False})
            self.assertFalse(guide_permission(path)[0])
            self.assertIsNone(fresh_json(path))

    def test_gestures_keep_chassis_stopped_and_return_to_rest(self):
        drive = AstribotDrive()
        gestures = GestureController(drive)
        for _ in range(100): drive.step(False)
        start = drive.position
        for name in ['wave', 'nod', 'point_right']:
            for step in range(250):
                fake_now = 100 + step * .01
                command = {'phase': 'guiding', 'gesture': name, 'gesture_started': 100, 'gesture_duration': 1.5}
                with patch('follow_sim.time.time', return_value=fake_now):
                    gestures.step(command, True)
                drive.step(False)
            self.assertTrue(gestures.step(None, True))
        self.assertLess(np.linalg.norm(drive.position - start), .01)
        self.assertTrue(np.isfinite(drive.data.qpos).all())


if __name__ == '__main__': unittest.main()
