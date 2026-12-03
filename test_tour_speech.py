import copy
import json
import time
import unittest
from unittest.mock import patch

import mujoco
import numpy as np

from follow_sim import AstribotDrive
from llm_upper import GeneratedUpperBody, validate_motion
from tour_dialogue import TourConversation, explicit_departure, load_tour_stations, validate_dialogue
from tour_speech import SpeechInteraction


def raster():
    return {'type':'right_hand_path','keyframes':[
        {'at':0,'xyz':[-.05,-.03,0]},{'at':.2,'xyz':[.05,-.03,0]},
        {'at':.4,'xyz':[.05,0,0]},{'at':.6,'xyz':[-.05,0,0]},
        {'at':.8,'xyz':[-.05,.03,.012]},{'at':1,'xyz':[.05,.03,.012]}]}


def arm():
    return {'type':'joint_keyframes','keyframes':[{'at':0,'joints':{'r1':.3,'r2':-.4,'r4':1}},
        {'at':.5,'joints':{'r1':.55,'r2':-.45,'r4':1.2}},
        {'at':1,'joints':{'r1':.3,'r2':-.4,'r4':1}}]}


def answer(station='P1',action='answer'):
    text='先用手示意喷嘴往返和逐层堆叠。' if station=='P1' else '根据本点资料介绍相关情况。'
    if station=='P3':text='下面是虚构的科研演示案例，不是学校实际成果。'
    return {'action':action,'segments':[{'speech':text,'motion':raster() if station=='P1' else arm()}],
            'follow_up':'您还有其他问题吗？','follow_up_motion':{'type':'rest'}}


class ContractTests(unittest.TestCase):
    def test_each_station_generates_speech_motion_and_followup(self):
        stations=load_tour_stations()
        self.assertEqual(set(stations),{f'P{i}' for i in range(1,7)})
        for sid in stations:
            reply=validate_dialogue(answer(sid),stations[sid],intro=True)
            self.assertIn('其他问题',reply['segments'][-1]['speech'])
            self.assertNotEqual(reply['segments'][0]['motion']['type'],'rest')
        p3=answer('P3');p3['segments'][0]['speech']='学校团队已经发布了突破性成果。'
        with self.assertRaises(ValueError):validate_dialogue(p3,stations['P3'],intro=True)

    def test_invalid_or_base_motion_cannot_reach_robot(self):
        for name,value in [('chassis_x',1),('r1',100),('r1',float('nan')),('r1',True)]:
            motion=arm();motion['keyframes'][0]['joints']={name:value}
            with self.assertRaises(ValueError):validate_motion(motion)
        bad=raster();bad['keyframes'][2]['at']=.1
        with self.assertRaises(ValueError):validate_motion(bad)
        no_question=answer();no_question['follow_up']='结束。'
        with self.assertRaises(ValueError):validate_dialogue(no_question,load_tour_stations()['P1'],True)

    def test_history_style_and_current_knowledge_are_sent_to_deepseek(self):
        from guide_core import DeepSeek
        client=DeepSeek('test-only');conversation=TourConversation(client,'专业深入')
        with patch.object(client,'post') as post:
            post.return_value.json.return_value={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(answer('P2'))}}]}
            conversation.reply('P2')
            conversation.reply('P2','调试通常先检查什么？')
            body=post.call_args.kwargs['json']
        self.assertIn('机器人调试区',body['messages'][0]['content'])
        self.assertIn('保留技术细节',body['messages'][0]['content'])
        self.assertEqual(body['messages'][-1]['content'],'调试通常先检查什么？')
        self.assertGreater(len(body['messages']),2)
        self.assertEqual(body['response_format'],{'type':'json_object'})

    def test_departure_requires_explicit_words(self):
        for text in ['没有其他问题了','没有了','继续吧','没有问题了，去下一站吧。']:
            self.assertTrue(explicit_departure(text))
        for text in ['我没有理解','不要继续','有没有其他问题','继续讲解吧','是的']:
            self.assertFalse(explicit_departure(text))
        self.assertTrue(explicit_departure('是的',pending=True))


class MotionTests(unittest.TestCase):
    def test_generated_nozzle_path_has_reachable_ik_and_moves_actual_hand(self):
        drive=AstribotDrive();upper=GeneratedUpperBody(drive)
        compiled=upper.compile(raster())
        self.assertLess(max(upper.ik_errors),.035)
        with patch('llm_upper.time.monotonic',return_value=0):upper.play(compiled,12)
        trace=[]
        for i in range(1500):
            upper.step(True,now=i*.01);drive.step(False)
            if 200<i<1050:
                R=drive.data.xmat[drive.base].reshape(3,3)
                trace.append(R.T@(drive.data.site_xpos[upper.site]-drive.data.xpos[drive.base]))
        trace=np.array(trace)
        self.assertGreater(np.ptp(trace[:,0]),.06)
        self.assertGreater(np.ptp(trace[:,1]),.025)
        self.assertTrue(upper.done)
        self.assertLess(np.linalg.norm(drive.data.qvel[drive.dadr]),.005)
        np.testing.assert_allclose(drive.data.ctrl[drive.actuators],0,atol=.005)

    def test_upper_actions_are_inhibited_while_chassis_is_moving(self):
        drive=AstribotDrive();upper=GeneratedUpperBody(drive);motion=upper.compile(arm())
        with patch('llm_upper.time.monotonic',return_value=0):upper.play(motion,10)
        for i in range(300):upper.step(False,now=i*.01);drive.step(True)
        np.testing.assert_allclose(upper.current,upper.rest,atol=1e-9)


class DialogueFlowTests(unittest.TestCase):
    def setUp(self):
        fake_status=patch('tour_speech.atomic_json')
        fake_status.start();self.addCleanup(fake_status.stop)

    def test_intro_questions_and_explicit_departure_all_use_model(self):
        from guide_core import DeepSeek
        client=DeepSeek('test-only');upper=GeneratedUpperBody(AstribotDrive())
        engine=SpeechInteraction(client,upper);engine.station='P1'
        questions=iter(['喷嘴为什么要来回移动？','没有其他问题了，去下一站吧。'])
        calls=[]
        def reply(sid,question=None,pending=False,feedback=''):
            calls.append(question)
            return validate_dialogue(answer('P1','depart' if question and '没有其他问题' in question else 'answer'),
                                    load_tour_stations()['P1'],question is None)
        with patch.object(engine.conversation,'reply',side_effect=reply),patch.object(engine,'_listen',side_effect=lambda g:next(questions)),patch.object(engine,'_play') as play:
            engine._run('intro','P1',0)
        self.assertEqual(len(calls),3)
        self.assertEqual(play.call_count,3)
        self.assertTrue(engine.depart_ready)
        self.assertEqual(engine.phase,'depart_ready')
        engine.close()

    def test_network_failure_keeps_station_and_never_requests_departure(self):
        from guide_core import DeepSeek
        engine=SpeechInteraction(DeepSeek('test-only'),GeneratedUpperBody(AstribotDrive()))
        with patch.object(engine.conversation,'reply',side_effect=RuntimeError('测试网络超时')):
            engine.start('P2');deadline=time.monotonic()+2
            while engine.phase!='error' and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(engine.phase,'error')
        self.assertEqual(engine.station,'P2')
        self.assertFalse(engine.depart_ready)
        engine.close()


if __name__=='__main__':unittest.main()
