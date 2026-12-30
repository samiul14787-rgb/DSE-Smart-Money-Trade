import json, os, time
from datetime import datetime, timezone, date, timedelta
from pathlib import Path
import requests

BASE="https://stockchartbd.com/api/v1.php"
OUT=Path("public/data"); OUT.mkdir(parents=True,exist_ok=True)
MAX=int(os.getenv("MAX_SYMBOLS_PER_RUN","100")); DELAY=float(os.getenv("REQUEST_DELAY","1.5"))
S=requests.Session(); S.headers["User-Agent"]="DSE-Smart-Money-Trade-Hub/1.0"

def get(params):
 r=S.get(BASE,params=params,timeout=25); r.raise_for_status(); return r.json()
def pick(o,*keys):
 for k in keys:
  if isinstance(o,dict) and o.get(k) not in (None,""): return o[k]
 return None
def n(o,*keys):
 try:return float(pick(o,*keys))
 except (TypeError,ValueError):return None
def rows(payload):
 raw=payload if isinstance(payload,list) else next((payload.get(k) for k in ("history","data","prices","rows") if isinstance(payload.get(k),list)),[])
 out=[]
 for x in raw:
  d=str(pick(x,"date","trading_date","trade_date","Date") or "")[:10]
  v=[n(x,*ks) for ks in (("open","Open"),("high","High"),("low","Low"),("close","ltp","Close"),("volume","Volume"))]
  if len(d)==10 and all(z is not None and z>=0 for z in v):out.append(dict(date=d,open=v[0],high=v[1],low=v[2],close=v[3],volume=v[4]))
 return sorted({x["date"]:x for x in out}.values(),key=lambda x:x["date"])
def ema(a,p):
 if len(a)<p:return []
 k=2/(p+1); out=[sum(a[:p])/p]
 for x in a[p:]:out.append(x*k+out[-1]*(1-k))
 return out
def rsi(a,p=14):
 if len(a)<=p:return None
 ds=[a[i]-a[i-1] for i in range(1,len(a))]
 g=sum(max(x,0) for x in ds[:p])/p;l=sum(max(-x,0) for x in ds[:p])/p
 for x in ds[p:]:g=(g*(p-1)+max(x,0))/p;l=(l*(p-1)+max(-x,0))/p
 return 100 if l==0 else 100-100/(1+g/l)
def mfi(a,p=14):
 if len(a)<=p:return None
 pos=neg=0
 for i in range(len(a)-p,len(a)):
  x,y=a[i],a[i-1]; t=(x["high"]+x["low"]+x["close"])/3; pt=(y["high"]+y["low"]+y["close"])/3; flow=t*x["volume"]
  if t>pt:pos+=flow
  elif t<pt:neg+=flow
 return 100 if neg==0 else 100-100/(1+pos/neg)
def weekly(a):
 b={}
 for x in a:
  d=date.fromisoformat(x["date"]); key=(d-timedelta(days=d.weekday())).isoformat()
  if key not in b:b[key]=dict(x,date=key)
  else:
   y=b[key];y["high"]=max(y["high"],x["high"]);y["low"]=min(y["low"],x["low"]);y["close"]=x["close"];y["volume"]+=x["volume"]
 return [b[k] for k in sorted(b)]
def analyze(a):
 if len(a)<205:return {"signal":"UNVERIFIED","score":None,"reason":"Need at least 205 daily candles","observations":len(a)}
 c=[x["close"] for x in a]; e20=ema(c,20);e50=ema(c,50);e200=ema(c,200); w=weekly(a);wc=[x["close"] for x in w]
 rd=rsi(c);rw=rsi(wc);md=mfi(a);mw=mfi(w)
 fast=ema(c,12);slow=ema(c,26); macd=[x-y for x,y in zip(fast[14:],slow)]; sig=ema(macd,9); hist=macd[-1]-sig[-1] if sig else None
 base=sum(x["volume"] for x in a[-21:-1])/20; rv=a[-1]["volume"]/base if base else None
 we20=ema(wc,20);we50=ema(wc,50)
 checks=[rd is not None and rd>50,rw is not None and rw>50,md is not None and md>50,mw is not None and mw>50,a[-1]["close"]>e20[-1]>e50[-1]>e200[-1],bool(we20 and we50 and wc[-1]>we20[-1]>we50[-1]),hist is not None and hist>0,rv is not None and rv>=1.5,a[-1]["close"]>e50[-1]]
 labels=["Daily RSI > 50","Weekly RSI > 50","Daily MFI > 50","Weekly MFI > 50","Price > EMA20 > EMA50 > EMA200","Weekly price/EMA trend","MACD histogram positive","RVOL >= 1.5","Price > EMA50"]
 score=round(100*sum(checks)/len(checks)); early=rd is not None and 45<=rd<=60 and md is not None and md>50 and rv is not None and rv>=1.1 and e20[-1]>=e50[-1] and a[-1]["close"]>=e50[-1]
 signal="CONFIRMED BUY" if all(checks) else "WATCH" if early else "AVOID"
 return {"signal":signal,"score":score,"close":a[-1]["close"],"rsi":rd,"weekly_rsi":rw,"mfi":md,"weekly_mfi":mw,"rvol":rv,"ema20":e20[-1],"ema50":e50[-1],"ema200":e200[-1],"macd_hist":hist,"failed_conditions":[z for z,ok in zip(labels,checks) if not ok],"observations":len(a),"latest_date":a[-1]["date"],"history":a}
def main():
 p=get({"endpoint":"companies"}); companies=p if isinstance(p,list) else next((p.get(k) for k in ("companies","data","results") if isinstance(p.get(k),list)),[])
 symbols=[]
 for x in companies:
  s=str(pick(x,"symbol","trading_code","code") or "").strip()
  if s and s not in symbols:symbols.append(s)
 if not symbols:raise RuntimeError("No symbols in companies response")
 statefile=OUT/"rotation.json"; state=json.loads(statefile.read_text()) if statefile.exists() else {"offset":0}
 off=int(state.get("offset",0))%len(symbols); batch=[symbols[(off+i)%len(symbols)] for i in range(min(MAX,len(symbols)))]
 result=[];errors=[]
 for i,s in enumerate(batch):
  try:
   h=get({"endpoint":"history","symbol":s,"limit":1000}); a=rows(h)
   if a:result.append({"symbol":s,**analyze(a)})
   else:errors.append({"symbol":s,"error":"No valid OHLCV"})
  except Exception as e:errors.append({"symbol":s,"error":str(e)[:160]})
  if i+1<len(batch):time.sleep(DELAY)
 nxt=(off+len(batch))%len(symbols); statefile.write_text(json.dumps({"offset":nxt,"universe":len(symbols)},indent=2))
 data={"source":"StockChartBD public API","generated_at":datetime.now(timezone.utc).isoformat(),"universe_count":len(symbols),"requested_this_run":len(batch),"valid_history_count":len(result),"coverage_percent":round(100*len(result)/len(symbols),1),"errors":errors,"results":sorted(result,key=lambda x:x.get("score") if x.get("score") is not None else -1,reverse=True)}
 (OUT/"scan.json").write_text(json.dumps(data,separators=(",",":")))
 print(json.dumps({k:v for k,v in data.items() if k!="results"},indent=2))
 if not result:raise RuntimeError("No valid OHLCV returned; no signals published")
if __name__=="__main__":main()
