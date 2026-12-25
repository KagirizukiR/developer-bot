"""Minimal Discord Gateway WSS transport (WebSocket/GatewayIO only).
Copied into this repo so the developer bot has no ruru-repo dependency.
REST egress stays in developer_gateway.Egress (single egress).
"""
import os,sys
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import base64,json,queue,random,socket,ssl,struct,threading,time
import urllib.error,urllib.parse
# 全投稿観察用にreactions/DM含む(DMはgateway_runで観測のみ)
INTENTS = 1 | 2 | 512 | 32768 | 128 | 256 | 1024 | 4096 | 8192
RESUME_CLOSE = {4000, 4001, 4002, 4003, 4005, 4007, 4008, 4009}

def _head(sock,ok,label):
 buf=b""
 while b"\r\n\r\n" not in buf:
  chunk=sock.recv(4096)
  if not chunk:raise ConnectionError(label+" closed")
  buf+=chunk
 head,rest=buf.split(b"\r\n\r\n",1)
 if ok not in head.split(b"\r\n",1)[0]:raise ConnectionError(label+" rejected")
 return rest
def _mask(data,mask):return bytes(b^mask[i%4] for i,b in enumerate(data))


class WebSocket:
 def __init__(self,url):
  parsed=urllib.parse.urlparse(url);host,port=parsed.hostname,parsed.port or 443;proxy=urllib.parse.urlparse(os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "")
  raw=socket.create_connection((proxy.hostname or host,proxy.port or 8080 if proxy.hostname else port),timeout=15)
  if proxy.hostname:
   req=f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n"
   if proxy.username:
    auth=urllib.parse.unquote(proxy.username)+(":"+urllib.parse.unquote(proxy.password) if proxy.password else "")
    req+="Proxy-Authorization: Basic "+base64.b64encode(auth.encode()).decode()+"\r\n"
   raw.sendall((req+"\r\n").encode());_head(raw,b" 200 ","proxy CONNECT")
  self.sock=ssl.create_default_context().wrap_socket(raw,server_hostname=host);key=base64.b64encode(os.urandom(16)).decode()
  path=(parsed.path or "/")+("?"+parsed.query if parsed.query else "")
  req=(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
   "Sec-WebSocket-Version: 13\r\n\r\n")
  self.sock.sendall(req.encode());self.buf=_head(self.sock,b" 101 ","gateway handshake")
  self.sock.settimeout(15)
 def _read(self,n):
  while len(self.buf)<n:
   try:chunk=self.sock.recv(65536)
   except socket.timeout:continue  # 部分フレーム保持(境界ずれでACK喪失防止)
   if not chunk:
    raise ConnectionError("gateway closed")
   self.buf+=chunk
  out,self.buf=self.buf[:n],self.buf[n:];return out
 def send(self,payload,opcode=1):
  lock=self.__dict__.setdefault("_send_lock",threading.Lock())
  with lock:return self._send_locked(payload,opcode)
 def _send_locked(self,payload,opcode=1):
  data=payload if isinstance(payload,bytes) else json.dumps(payload,separators=(",",":")).encode()
  mask=os.urandom(4);n=len(data);head=bytearray([0x80|opcode])
  if n<126:head.append(0x80|n)
  elif n<65536:head.append(0x80|126);head+=struct.pack("!H",n)
  else:head.append(0x80|127);head+=struct.pack("!Q",n)
  head+=mask;self.sock.sendall(bytes(head)+_mask(data,mask))
 def recv(self):
  payload=b""
  while True:
   b0,b1=self._read(2);fin,op=bool(b0&0x80),b0&0x0F;masked,n=bool(b1&0x80),b1&0x7F
   if n in (126,127):n=struct.unpack("!H" if n==126 else "!Q",self._read(2 if n==126 else 8))[0]
   mask=self._read(4) if masked else None;data=self._read(n) if n else b""
   if mask:data=_mask(data,mask)
   if op==9:self.send(data,opcode=10);continue
   if op==8:raise ConnectionError("gateway close %d"%(struct.unpack("!H",data[:2])[0] if len(data)>=2 else 1006))
   payload+=data
   if fin:return payload.decode("utf-8","replace")
 def close(self):
  try:self.send(b"",opcode=8)
  except OSError:pass
  try:self.sock.shutdown(socket.SHUT_RDWR)
  except OSError:pass
  self.sock.close()
 def set_timeout(self,timeout):self.sock.settimeout(timeout)
 def shutdown(self):self.sock.shutdown(socket.SHUT_RDWR)


class GatewayIO:
 """受信/heartbeat専用thread。重いmain処理中もACK/heartbeatを止めず、
 ACK(op11)はqueueへ入れず受信threadで即処理する。"""
 def __init__(self,ws,interval,seq=None,health_cb=None):
  self.ws,self.interval,self.seq=ws,float(interval),seq
  self.ack=True;self.last_ack=self.last_recv=time.monotonic()
  self.error=None;self.packets=queue.Queue();self.health_cb=health_cb
  self.dropped_low_priority=0;self._health_at=0
  self.stop=threading.Event();self.threads=[]
 def _note_health(self,force=False):
  t=time.monotonic()
  if not self.health_cb or (not force and t-self._health_at<15):return
  self._health_at=t
  try:self.health_cb(self)
  except Exception:pass
 def start(self):
  for fn in (self._recv_loop,self._hb_loop):
   th=threading.Thread(target=fn,daemon=True);th.start();self.threads.append(th)
  return self
 def _fail(self,exc):
  if self.error is None:self.error=exc;self.packets.put(None)
  self.stop.set()
 def _recv_loop(self):
  while not self.stop.is_set():
   try:raw=self.ws.recv()
   except socket.timeout:continue
   except Exception as exc:
    if not self.stop.is_set():self._fail(exc)
    return
   try:packet=json.loads(raw)
   except Exception as exc:self._fail(exc);return
   self.last_recv=time.monotonic();seq_new=packet.get("s")
   if seq_new is not None and (self.seq is None or seq_new>self.seq):self.seq=seq_new
   op=packet.get("op")
   if op==11:
    self.ack=True;self.last_ack=time.monotonic();self._note_health();continue
   if op==1:
    try:self.ws.send({"op":1,"d":self.seq})
    except Exception as exc:self._fail(exc);return
    continue
   if self.packets.qsize()>=100 and packet.get("t") in (
    "PRESENCE_UPDATE","TYPING_START"):
    self.dropped_low_priority+=1;self._note_health();continue
   packet["_recv_mono"]=time.monotonic();self.packets.put(packet)
   self._note_health()
 def _hb_loop(self):
  if self.stop.wait(self.interval*random.random()):return
  while not self.stop.is_set():
   # ACKはinterval境界で遅着しうる。last_ackから1.5interval超で
   # 初めてゾンビ判定し、境界競合の誤切断を避ける。
   if not self.ack and time.monotonic()-self.last_ack>self.interval*1.5:
    self._fail(ConnectionError("heartbeat ack missing"))
    try:self.ws.shutdown()
    except Exception:pass
    return
   self._note_health(force=True);self.ack=False
   try:self.ws.send({"op":1,"d":self.seq})
   except Exception as exc:
    if not self.stop.is_set():self._fail(exc)
    return
   if self.stop.wait(self.interval):return
 def get(self,timeout=1):
  try:return self.packets.get(timeout=timeout)
  except queue.Empty:return "timeout"
 def close(self):self.stop.set()
 def sequence(self):
  return self.seq
 def queue_depth(self):
  return self.packets.qsize()
 def failure(self):
  return self.error
 def health_snapshot(self):
  t=time.monotonic()
  return {"sequence":self.seq,"packet_queue_depth":self.packets.qsize(),
   "gateway_ack_age_s":round(t-self.last_ack,1),
   "gateway_recv_age_s":round(t-self.last_recv,1),
   "dropped_low_priority":self.dropped_low_priority}
