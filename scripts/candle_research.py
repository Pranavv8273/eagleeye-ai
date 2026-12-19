"""Candle-pattern cohort research with chronological holdout; not a trading signal."""
from __future__ import annotations
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo
from historical_intraday_data import fetch_historical_intraday_candles

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "intraday-research.json"
HORIZON = 3


def classify_candle(prev: dict | None, bar: dict, prior_bars: list[dict]) -> list[str]:
    o,h,l,c,v = (float(bar[k]) for k in ("open","high","low","close","volume"))
    span=max(h-l, 1e-9); body=abs(c-o); upper=h-max(o,c); lower=min(o,c)-l
    labels=[]
    if body/span <= 0.10: labels.append("doji")
    if lower/span >= 0.60 and upper/span <= 0.15 and body/span <= 0.30: labels.append("hammer")
    if upper/span >= 0.60 and lower/span <= 0.15 and body/span <= 0.30: labels.append("shooting_star")
    if prev:
        po,pc=float(prev["open"]),float(prev["close"])
        if c>o and pc<po and o<=pc and c>=po: labels.append("bullish_engulfing")
        if c<o and pc>po and o>=pc and c<=po: labels.append("bearish_engulfing")
    if len(prior_bars)>=5:
        avg=mean(float(x["volume"]) for x in prior_bars[-5:])
        if avg>0 and v/avg>=2 and c>o: labels.append("high_volume_bullish")
        if avg>0 and v/avg>=2 and c<o: labels.append("high_volume_bearish")
    if body/span>=0.75:
        labels.append("bullish_marubozu" if c>o else "bearish_marubozu" if c<o else "doji")
    return list(dict.fromkeys(labels))


def build_observations(candles: list[dict], symbol: str) -> list[dict]:
    parsed=[]
    for row in candles:
        try:
            stamp=datetime.fromisoformat(str(row["timestamp"]).replace("Z","+00:00")).astimezone(IST)
            values={k:float(row[k]) for k in ("open","high","low","close","volume")}
            if values["close"]<=0 or values["volume"]<0 or values["high"]<max(values["open"],values["close"],values["low"]) or values["low"]>min(values["open"],values["close"]):
                continue
            parsed.append((stamp,values))
        except (KeyError,TypeError,ValueError):
            continue
    parsed.sort(key=lambda x:x[0])
    by_day=defaultdict(list)
    for stamp,bar in parsed:
        if stamp.weekday()<5 and 9*60+15<=stamp.hour*60+stamp.minute<=15*60+30:
            by_day[stamp.date()].append((stamp,bar))
    observations=[]
    for day,items in sorted(by_day.items()):
        for i in range(5,len(items)-HORIZON):
            stamp,bar=items[i]
            future=items[i+HORIZON]
            # Never bridge overnight, missing bars, or a malformed time sequence.
            if any((items[j+1][0]-items[j][0])!=timedelta(minutes=5) for j in range(i,i+HORIZON)):
                continue
            if future[0].date()!=day or bar["close"]<=0: continue
            prev=items[i-1][1]
            labels=classify_candle(prev,bar,[x[1] for x in items[max(0,i-5):i]])
            if not labels: continue
            ret=(future[1]["close"]/bar["close"]-1)*100
            for label in labels:
                observations.append({"symbol":symbol,"date":day.isoformat(),"timestamp":stamp.isoformat(),"pattern":label,"forward_3bar_return_pct":ret})
    return observations


def summarize(observations: list[dict]) -> dict:
    days=sorted({x["date"] for x in observations})
    if len(days)<5:
        return {"status":"INSUFFICIENT_HISTORY","sessions":len(days),"patterns":[]}
    split=max(1,min(len(days)-1,int(len(days)*0.7)))
    cutoff=days[split]
    output=[]
    for pattern in sorted({x["pattern"] for x in observations}):
        train=[x["forward_3bar_return_pct"] for x in observations if x["pattern"]==pattern and x["date"]<cutoff]
        test=[x["forward_3bar_return_pct"] for x in observations if x["pattern"]==pattern and x["date"]>=cutoff]
        if not train and not test: continue
        row={"pattern":pattern,"train_n":len(train),"test_n":len(test)}
        for name,vals in (("train",train),("test",test)):
            if vals:
                row[name+"_mean_pct"]=round(mean(vals),4)
                row[name+"_median_pct"]=round(median(vals),4)
                row[name+"_positive_rate_pct"]=round(sum(v>0 for v in vals)/len(vals)*100,2)
        output.append(row)
    return {"status":"RESEARCH_ONLY","sessions":len(days),"train_through":days[split-1],"test_from":cutoff,"horizon":"next 3 consecutive 5-minute candles","patterns":output}


def main():
    config=json.loads(WATCHLIST.read_text())
    symbols=[x["symbol"] if isinstance(x,dict) else x for x in config.get("symbols",[])]
    all_results=[]
    for symbol in symbols:
        try:
            candles=fetch_historical_intraday_candles(symbol)
            obs=build_observations(candles,symbol)
            all_results.append({"symbol":symbol,"provider":"Yahoo Finance unofficial; not exchange-licensed","candles":len(candles),"observations":len(obs),"research":summarize(obs)})
        except Exception as exc:
            all_results.append({"symbol":symbol,"provider":"Yahoo Finance unofficial; not exchange-licensed","error":type(exc).__name__,"research":{"status":"UNAVAILABLE","patterns":[]}})
    OUTPUT.write_text(json.dumps({"generated_at":datetime.now(IST).isoformat(),"mode":"HISTORICAL_CANDLE_RESEARCH","warning":"Descriptive historical cohorts, not predictive probabilities. Yahoo intraday history is unofficial and may be incomplete. Returns exclude fees, spread, slippage and market impact.","results":all_results},indent=2)+"\n")

if __name__=="__main__": main()
