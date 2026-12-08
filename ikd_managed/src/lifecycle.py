"""Per-launch identity and monotonic liveness, independent of optional sources."""
import threading,copy

class LoopWatch:
 def __init__(self,run_id,pid,started,grace=240):self.run_id=run_id;self.pid=pid;self.started=started;self.grace=grace;self.seq=None;self.progress_at=started;self.latest=None;self.lock=threading.Lock()
 def state(self,h,alive,clock):
  with self.lock:return self._state(h,alive,clock)
 def _state(self,h,alive,clock):
  reason=None
  if not alive:return dict(state='failed',live=False,ready=False,reason='Worker exited')
  valid=isinstance(h,dict) and h.get('run_id')==self.run_id and h.get('pid')==self.pid and isinstance(h.get('cycle_sequence'),int) and h['cycle_sequence']>=1
  if not valid:
   initial=clock-self.started<=self.grace
   return dict(state='initializing' if initial else 'failed',live=initial,ready=False,reason='Waiting for this launch first completed cycle',run_id=self.run_id)
  if self.latest and h['cycle_sequence']<self.latest['cycle_sequence'] and isinstance(h.get('loop_monotonic'),(int,float)) and h['loop_monotonic']<=self.latest['loop_monotonic']:h=self.latest
  sequence=h['cycle_sequence'];stamp=h.get('loop_monotonic')
  if self.seq is None or sequence>self.seq:self.seq=sequence;self.progress_at=clock
  elif sequence<self.seq:reason='Sequence regressed inside the same launch'
  if not isinstance(stamp,(int,float)) or not 0<=clock-stamp<=self.grace:reason='Missing or stale monotonic heartbeat'
  if clock-self.progress_at>self.grace:reason='Loop sequence stopped advancing'
  if reason:return dict(state='failed',live=False,ready=False,reason=reason,run_id=self.run_id)
  self.latest=copy.copy(h)
  connected=h.get('api_connected') is True and h.get('ha_connected') is True
  analysis=h.get('analysis_monotonic');analysis_ready=isinstance(analysis,(int,float)) and 0<=clock-analysis<=180
  if connected and not analysis_ready:
   stale=clock-(analysis if isinstance(analysis,(int,float)) else self.started)>self.grace
   return dict(state='failed' if stale else 'initializing' if analysis is None else 'waiting_source',live=not stale,ready=False,reason='No recent completed analysis cycle',run_id=self.run_id)
  quality=h.get('data_quality',{});partial=any(v not in ['ok','online','fresh','stable_confirmed'] for v in quality.values())
  state='waiting_source' if not connected else 'partial_data' if partial else 'online'
  return dict(state=state,live=True,ready=connected,reason='Waiting for HA API/WebSocket' if not connected else None,run_id=self.run_id,cycle_sequence=sequence,heartbeat_age_seconds=round(clock-stamp,2),sources=quality)

class TimeQuality:
 def __init__(self):self.previous=None;self.last_jump=None
 def observe(self,wall,mono):
  if self.previous:
   difference=(wall-self.previous[0])-(mono-self.previous[1])
   if abs(difference)>2:self.last_jump=(mono,difference)
  self.previous=(wall,mono);recent=self.last_jump is not None and mono-self.last_jump[0]<300
  return dict(status='clock_adjustment' if recent else 'consistent_within_session',absolute_ntp_verified=False,wall_minus_monotonic_jump_seconds=round(self.last_jump[1],3) if recent else None,history_clock='source UTC preserved',timeout_clock='monotonic',display_zone='Europe/Warsaw')
