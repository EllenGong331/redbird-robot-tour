#!/usr/bin/env python3
"""Camera-based visitor following signal; no robot motion is commanded here."""
import argparse
import json
import os
from pathlib import Path
import queue
import statistics
import tempfile
import threading
import time

import cv2

ROOT = Path(__file__).resolve().parent


class FollowGate:
    def __init__(self, near_width, far_width, stop_after=1.0, resume_after=0.3, stale_after=0.5):
        if near_width <= far_width or far_width <= 0:
            raise ValueError('恢复阈值必须大于暂停阈值，且都必须大于零')
        self.near_width, self.far_width = near_width, far_width
        self.stop_after, self.resume_after, self.stale_after = stop_after, resume_after, stale_after
        self.moving = False
        self.since = None
        self.condition = None
        self.last_frame = None

    def update(self, widths, timestamp):
        self.last_frame = timestamp
        condition = max(widths, default=0) >= (self.far_width if self.moving else self.near_width)
        if condition != self.condition:
            self.condition, self.since = condition, timestamp
        if self.moving and not condition and timestamp - self.since >= self.stop_after:
            self.moving, self.since = False, None
            self.condition = None
        elif not self.moving and condition and timestamp - self.since >= self.resume_after:
            self.moving, self.since = True, None
            self.condition = None

    def status(self, now):
        if self.last_frame is None or now - self.last_frame > self.stale_after:
            self.moving, self.condition, self.since = False, None, None
            return 'stale'
        return 'moving' if self.moving else 'waiting'


def write_status(path, state, widths, captured_at, error=None):
    if not path:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {'state': state, 'can_move': state == 'moving', 'face_widths_px': widths,
            'updated_at_unix': time.time(), 'frame_age_seconds': None if captured_at is None else max(0, time.monotonic() - captured_at),
            'error': error}
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.follower-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def capture_worker(args, frames, stop):
    cap = None
    try:
        cap = cv2.VideoCapture(args.camera)
        if not cap.isOpened():
            raise RuntimeError(f'无法打开摄像头 {args.camera}；请检查设备和权限，或尝试 --camera 其他编号')
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
        detector = cv2.FaceDetectorYN.create(str(args.model), '', (args.width, args.height), args.score, 0.3, 5000)
        while not stop.is_set():
            ok, frame = cap.read()
            if not ok:
                raise RuntimeError('摄像头读取失败')
            captured = time.monotonic()
            h, w = frame.shape[:2]
            detector.setInputSize((w, h))
            _, faces = detector.detect(frame)
            boxes = [] if faces is None else [tuple(map(int, f[:4])) for f in faces]
            item = (frame, boxes, captured, None)
            try:
                frames.get_nowait()
            except queue.Empty:
                pass
            frames.put_nowait(item)
    except Exception as exc:
        try:
            frames.get_nowait()
        except queue.Empty:
            pass
        frames.put_nowait((None, [], None, str(exc)))
    finally:
        if cap is not None:
            cap.release()


def main():
    p = argparse.ArgumentParser(description='摄像头人脸跟随状态检测')
    p.add_argument('--mode', choices=('size', 'calibrated'), default='size', help='size: 免标定人脸比例；calibrated: 距离标定')
    p.add_argument('--near-ratio', type=float, default=0.10, help='恢复时人脸宽度占画面宽度的比例，默认 0.10')
    p.add_argument('--far-ratio', type=float, default=0.08, help='行走时需保持的人脸宽度比例，默认 0.08')
    p.add_argument('--camera', type=int, default=0)
    p.add_argument('--width', type=int, default=640)
    p.add_argument('--height', type=int, default=480)
    p.add_argument('--model', type=Path, default=ROOT / 'models/face_detection_yunet_2023mar.onnx')
    p.add_argument('--calibration', type=Path, default=ROOT / 'calibration.json')
    p.add_argument('--status-file', type=Path, default=ROOT / 'follower_status.json')
    p.add_argument('--score', type=float, default=0.8)
    p.add_argument('--stop-after', type=float, default=1.0)
    p.add_argument('--resume-after', type=float, default=0.3)
    p.add_argument('--stale-after', type=float, default=0.5)
    p.add_argument('--no-window',action='store_true',help='由导览平台展示摄像头，不单独打开窗口')
    p.add_argument('--preview-file',type=Path,help='本机平台摄像头预览 JPEG')
    args = p.parse_args()
    if args.no_window and args.mode!='size':p.error('无窗口模式请使用免标定 size 模式')
    if min(args.stop_after, args.resume_after, args.stale_after) <= 0:
        p.error('时间阈值必须大于零')
    if not 0 < args.far_ratio < args.near_ratio <= 1:
        p.error('比例需要满足 0 < far-ratio < near-ratio <= 1')
    if not args.model.is_file():
        p.error(f'找不到模型：{args.model}')
    calibration = {}
    if args.mode == 'calibrated' and args.calibration.exists():
        try:
            calibration = json.loads(args.calibration.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            p.error(f'无法读取标定文件：{exc}')
    gate = None
    frames, stop = queue.Queue(maxsize=1), threading.Event()
    threading.Thread(target=capture_worker, args=(args, frames, stop), daemon=True).start()
    last_frame, last_boxes, captured = None, [], None
    sample = None
    error = None
    preview_at=0
    if args.mode == 'size':
        print(f'免标定模式：脸宽达到画面 {args.near_ratio:.0%} 持续 {args.resume_after:g} 秒可走，低于 {args.far_ratio:.0%} 持续 {args.stop_after:g} 秒等待；按 Q 退出。', flush=True)
    else:
        print('按 1 开始 1.8 米标定，按 2 开始 2.0 米标定（各采样 3 秒）；按 Q 退出。', flush=True)
    try:
        while True:
            try:
                frame, boxes, ts, err = frames.get(timeout=0.03)
                if err:
                    error = err
                    print(err, flush=True)
                    break
                last_frame, last_boxes, captured = frame, boxes, ts
                h, w = frame.shape[:2]
                if args.mode == 'size':
                    if gate is None or gate.near_width != args.near_ratio * w:
                        gate = FollowGate(args.near_ratio * w, args.far_ratio * w, args.stop_after, args.resume_after, args.stale_after)
                elif calibration.get('resolution') != [w, h] or calibration.get('camera') != args.camera:
                    gate = None
                elif gate is None and 'near_width' in calibration and 'far_width' in calibration:
                    try:
                        gate = FollowGate(calibration['near_width'], calibration['far_width'], args.stop_after, args.resume_after, args.stale_after)
                    except (ValueError, TypeError) as exc:
                        error = f'标定无效：{exc}，请重新标定'
                if gate:
                    gate.update([b[2] for b in boxes], ts)
                if sample is not None and boxes:
                    sample['widths'].append(max(b[2] for b in boxes))
            except queue.Empty:
                pass
            now = time.monotonic()
            if sample and now - sample['start'] >= 3:
                if len(sample['widths']) >= 5 and last_frame is not None:
                    h, w = last_frame.shape[:2]
                    if calibration.get('resolution') != [w, h] or calibration.get('camera') != args.camera:
                        calibration = {'resolution': [w, h], 'camera': args.camera}
                    calibration[sample['key']] = statistics.median(sample['widths'])
                    args.calibration.write_text(json.dumps(calibration, ensure_ascii=False, indent=2), encoding='utf-8')
                    gate, error = None, None
                    print(f"标定完成 {sample['key']}: {calibration[sample['key']]} px ({len(sample['widths'])} 帧)", flush=True)
                else:
                    print('标定失败：有效人脸帧不足，请正对镜头重试。', flush=True)
                sample = None
            state = gate.status(now) if gate else ('stale' if captured is None or now - captured > args.stale_after else 'uncalibrated')
            write_status(args.status_file, state, [b[2] for b in last_boxes], captured, error)
            if last_frame is not None:
                display = last_frame.copy()
                for x, y, w, h in last_boxes:
                    cv2.rectangle(display, (x, y), (x+w, y+h), (0, 255, 0), 2)
                    cv2.putText(display, f'{w}px {w/display.shape[1]:.1%}', (x, max(20, y-8)), cv2.FONT_HERSHEY_SIMPLEX, .6, (0,255,0), 2)
                label = state.upper() + (' - CALIBRATING' if sample else '')
                cv2.putText(display, label, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, .7, (0,255,0) if state == 'moving' else (0,0,255), 2)
                hint = f'SIZE: resume {args.near_ratio:.0%} / hold {args.far_ratio:.0%}  Q: quit' if args.mode == 'size' else '1: 1.8m  2: 2.0m  Q: quit'
                cv2.putText(display, hint, (12, 58), cv2.FONT_HERSHEY_SIMPLEX, .5, (255,255,255), 1)
                if args.preview_file and now-preview_at>.12:
                    ok,encoded=cv2.imencode('.jpg',display,[cv2.IMWRITE_JPEG_QUALITY,88])
                    if ok:
                        args.preview_file.parent.mkdir(parents=True,exist_ok=True)
                        tmp=args.preview_file.with_suffix('.tmp')
                        tmp.write_bytes(encoded.tobytes());os.replace(tmp,args.preview_file)
                    preview_at=now
                if not args.no_window:cv2.imshow('Visitor follow detector', display)
            key = (cv2.waitKey(1) & 0xff) if not args.no_window else -1
            if key in (ord('q'), 27):
                break
            if args.mode == 'calibrated' and key in (ord('1'), ord('2')):
                sample = {'key': 'near_width' if key == ord('1') else 'far_width', 'start': now, 'widths': []}
                gate = None
                # Paused during calibration, including frames received before it finishes.
                calibration = dict(calibration)
                calibration.pop(sample['key'], None)
                print('正在采样，请在对应距离正对摄像头保持 3 秒。', flush=True)
    finally:
        stop.set()
        write_status(args.status_file, 'stopped', [], captured, error)
        cv2.destroyAllWindows()
    return 1 if error else 0


if __name__ == '__main__':
    raise SystemExit(main())
