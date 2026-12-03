import json
import queue
import unittest
from unittest.mock import Mock, patch

import numpy as np

from guide_core import DeepSeek
from tour_dialogue import TourConversation, explicit_departure
from tour_speech import SpeechInteraction
from voice_interrupt import UtteranceDetector


class InterruptTests(unittest.TestCase):
    def setUp(self):
        self.status=patch('tour_speech.atomic_json');self.status.start();self.addCleanup(self.status.stop)
        # The flow is driven synchronously, without recording a real microphone.
        self.thread=patch('tour_speech.threading.Thread.start');self.thread.start();self.addCleanup(self.thread.stop)
        self.upper=Mock(done=True)
        self.engine=SpeechInteraction(DeepSeek('test-only'),self.upper)
        self.engine.station='P1';self.engine.phase='speaking'
        self.addCleanup(self.engine.close)

    def test_voice_onset_stops_speaker_and_invalidates_old_motion_and_response(self):
        player=Mock();player.poll.return_value=None;self.engine.player=player
        old=self.engine.generation;token=self.engine.begin_voice_input()
        player.terminate.assert_called_once();self.upper.relax.assert_called()
        self.assertEqual(self.engine.phase,'interrupting')
        with self.assertRaises(InterruptedError):self.engine._check(old)
        self.assertFalse(self.engine._set('speaking',generation=old,text='旧讲解'))
        self.assertFalse(self.engine.finish_voice_input(old,'去下一站吧'))
        self.assertFalse(self.engine.depart_ready)
        self.assertTrue(self.engine.finish_voice_input(token,'请简短讲一下'))
        self.assertEqual(self.engine.jobs.get_nowait(),('question:请简短讲一下','P1',token))

    def test_latest_utterance_supersedes_earlier_recognition(self):
        first=self.engine.begin_voice_input();second=self.engine.begin_voice_input()
        self.assertFalse(self.engine.finish_voice_input(first,'去下一站吧'))
        self.assertTrue(self.engine.finish_voice_input(second,'继续讲解'))
        self.assertEqual(self.engine.jobs.qsize(),1)
        self.assertFalse(self.engine.depart_ready)

    def test_unclear_interrupt_keeps_station_without_departure(self):
        token=self.engine.begin_voice_input();self.engine.voice_input_failed(token)
        self.assertEqual(self.engine.station,'P1');self.assertEqual(self.engine.phase,'listening')
        self.assertFalse(self.engine.depart_ready)
        self.assertEqual(self.engine.jobs.get_nowait(),('listen','P1',token))

    def test_text_can_interrupt_while_speaking(self):
        self.assertTrue(self.engine.submit('直接去下一个点吧'))
        job=self.engine.jobs.get_nowait();self.assertEqual(job[0],'question:直接去下一个点吧')
        self.assertFalse(self.engine.depart_ready)  # Still needs model farewell and arms to settle.

    def test_direct_next_point_is_explicit_but_continue_talking_is_not(self):
        for text in ['直接去下一个点吧','去下一个点位','我们直接前往下一站吧']:
            self.assertTrue(explicit_departure(text))
        for text in ['不要去下一个点吧','继续讲解','别去下一站','下一站有什么','简短讲一下']:
            self.assertFalse(explicit_departure(text))


class DetectorTests(unittest.TestCase):
    def test_short_click_does_not_interrupt_but_sustained_voice_keeps_lead_in(self):
        detector=UtteranceDetector()
        silent=np.zeros(320,dtype='<i2').tobytes()
        speech=np.full(320,1400,dtype='<i2').tobytes()
        for _ in range(20):self.assertEqual(detector.feed(silent),(False,None))
        for _ in range(5):self.assertFalse(detector.feed(speech)[0])
        detector.feed(silent)
        events=[detector.feed(speech) for _ in range(20)]
        self.assertEqual(sum(start for start,_ in events),1)
        for _ in range(39):self.assertIsNone(detector.feed(silent)[1])
        onset,pcm=detector.feed(silent)
        self.assertIsNotNone(pcm);self.assertIn(speech,pcm)
        self.assertFalse(detector.voiced)


class BriefModelTests(unittest.TestCase):
    def test_brief_instruction_rejects_long_response_then_uses_model_short_speech_and_motion(self):
        client=DeepSeek('test-only');conversation=TourConversation(client)
        long={'action':'answer','segments':[{'speech':'长'*130,'motion':{'type':'rest'}}],
              'follow_up':'您还有其他问题吗？','follow_up_motion':{'type':'rest'}}
        short={**long,'segments':[{'speech':'3D 打印把模型切成薄层，再由喷嘴逐层堆出实体，方便验证和改进设计。',
            'motion':{'type':'joint_keyframes','keyframes':[{'at':0,'joints':{'r1':.2}},{'at':1,'joints':{'r1':.3}}]}}]}
        responses=[{'choices':[{'finish_reason':'stop','message':{'content':json.dumps(x)}}]} for x in [long,short]]
        with patch.object(client,'post') as post:
            post.return_value.json.side_effect=responses
            result=conversation.reply('P1','请简短讲一下')
            system=post.call_args.kwargs['json']['messages'][0]['content']
        self.assertEqual(post.call_count,2)
        self.assertIn('不超过 100',system)
        self.assertEqual(result['segments'][0]['speech'],short['segments'][0]['speech'])
        self.assertEqual(result['segments'][0]['motion']['type'],'joint_keyframes')


if __name__=='__main__':unittest.main()
