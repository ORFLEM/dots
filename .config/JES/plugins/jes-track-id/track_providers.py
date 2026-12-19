"""Opt-in remote matching, with credentials supplied by the caller."""
import base64
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid

class ProviderError(Exception):
    pass

def config(provider):
    if provider == "audd":
        token=os.environ.get("JES_AUDD_TOKEN","")
        if not token:
            raise ProviderError("Не задан JES_AUDD_TOKEN.")
        return "https://api.audd.io/",{"api_token":token},"file"
    if provider=="acrcloud":
        host=os.environ.get("JES_ACR_HOST","")
        key=os.environ.get("JES_ACR_KEY","")
        secret=os.environ.get("JES_ACR_SECRET","")
        if not re.fullmatch(r"identify-[a-z0-9-]+\.acrcloud\.com",host) or not key or not secret:
            raise ProviderError("Нужны JES_ACR_HOST, JES_ACR_KEY и JES_ACR_SECRET.")
        return f"https://{host}/v1/identify",{"access_key":key,"secret":secret},"sample"
    raise ProviderError("Неизвестный движок.")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def request(provider,cfg,clip):
    url,fields,name=cfg
    fields=fields.copy()
    pcm=clip.read_bytes()
    if provider=="acrcloud":
        secret=fields.pop("secret")
        now=str(int(time.time()))
        message="\n".join(("POST","/v1/identify",fields["access_key"],"audio","1",now))
        fields.update(timestamp=now,data_type="audio",signature_version="1",
                      sample_bytes=str(len(pcm)),signature=base64.b64encode(
                      hmac.new(secret.encode(),message.encode(),hashlib.sha1).digest()).decode())
    b="jes-"+uuid.uuid4().hex
    parts=[]
    for k,v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="clip.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode())
    parts.extend((pcm,f"\r\n--{b}--\r\n".encode()))
    req=urllib.request.Request(url,data=b"".join(parts),headers={"Content-Type":f"multipart/form-data; boundary={b}"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=18) as res:
            payload=json.loads(res.read(512_000))
    except (OSError,ValueError) as e:
        raise ProviderError(f"{provider}: сервис не ответил или вернул ошибку.") from e
    return parse(provider,payload)

def parse(provider,payload):
    if not isinstance(payload,dict):
        raise ProviderError("Неверный ответ сервиса.")
    if provider=="audd":
        if payload.get("status")!="success":
            raise ProviderError("AudD вернул ошибку ключа, квоты или сервиса.")
        result=payload.get("result")
        if result is None:
            return None
        if not isinstance(result,dict):
            raise ProviderError("Неверный результат AudD.")
        return result.get("artist"),result.get("title")
    code=payload.get("status",{}).get("code") if isinstance(payload.get("status"),dict) else None
    if code==1001:
        return None
    if code!=0:
        raise ProviderError("ACRCloud вернул ошибку ключа, квоты или сервиса.")
    metadata=payload.get("metadata") or {}
    music=metadata.get("music",[]) if isinstance(metadata,dict) else []
    if not music or not isinstance(music[0],dict):
        return None
    r=music[0]
    artist=", ".join(a["name"] for a in r.get("artists",[]) if isinstance(a,dict) and isinstance(a.get("name"),str))
    return artist,r.get("title")

