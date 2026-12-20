"""Candle-pattern and market-context cohort research; never a trading signal."""
from __future__ import annotations
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median, stdev
from math import isfinite, comb
from zoneinfo import ZoneInfo
from historical_intraday_data import fetch_historical_intraday_candles

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "intraday-research.json"
HORIZONS = (1, 2, 3, 6)
HORIZON = max(HORIZONS)
T_CRITICAL_95 = {1:12.706,2:4.303,3:3.182,4:2.776,5:2.571,6:2.447,7:2.365,8:2.306,
                 9:2.262,10:2.228,11:2.201,12:2.179,13:2.160,14:2.145,15:2.131,
                 16:2.120,17:2.110,18:2.101,19:2.093,20:2.086,21:2.080,22:2.074,
                 23:2.069,24:2.064,25:2.060,26:2.056,27:2.052,28:2.048,29:2.045}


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


def ema(values: list[float], period: int) -> float:
    alpha=2/(period+1)
    result=values[0]
    for value in values[1:]:
        result=alpha*value+(1-alpha)*result
    return result


def classify_candle_structure(bar: dict) -> str:
    o,h,l,c=(float(bar[k]) for k in ("open","high","low","close"))
    span=max(h-l,1e-9)
    body_ratio=abs(c-o)/span
    close_location=(c-l)/span
    if body_ratio<=0.20:
        return "indecision_small_body"
    if c>o and body_ratio>=0.50 and close_location>=0.75:
        return "bullish_control_close"
    if c<o and body_ratio>=0.50 and close_location<=0.25:
        return "bearish_control_close"
    return "mixed_structure"


def market_context(day_items: list[tuple], index: int) -> str:
    bars=[x[1] for x in day_items[:index+1]]
    closes=[float(x["close"]) for x in bars]
    trend=("trend_up" if ema(closes,9)>ema(closes,20) else "trend_down") if len(closes)>=30 else "trend_unknown"
    volume=float(bars[-1]["volume"])
    prior_volumes=[float(x["volume"]) for x in bars[-21:-1]]
    avg_volume=mean(prior_volumes) if prior_volumes else 0
    relative=("relvol_unknown" if len(prior_volumes)<20 else
              "relvol_high" if avg_volume>0 and volume/avg_volume>=1.5 else "relvol_normal")
    total_volume=sum(float(x["volume"]) for x in bars)
    vwap=(sum(((float(x["high"])+float(x["low"])+float(x["close"]))/3)*float(x["volume"]) for x in bars)/total_volume) if total_volume>0 else closes[-1]
    vwap_side="above_vwap" if closes[-1]>vwap else "below_vwap"
    return "|".join((trend,vwap_side,relative))


def volatility_context(day_items: list[tuple], index: int) -> str:
    """Classify current 5-minute range against the prior 20 bars; descriptive only."""
    current = day_items[index][1]
    prior_ranges = [
        float(item[1]["high"]) - float(item[1]["low"])
        for item in day_items[max(0,index-20):index]
    ]
    if len(prior_ranges) < 20:
        return "range_unknown"
    baseline = median(prior_ranges) if prior_ranges else 0.0
    current_range = float(current["high"]) - float(current["low"])
    if baseline <= 0:
        return "range_unknown"
    ratio = current_range / baseline
    if ratio >= 1.5:
        return "range_expansion"
    if ratio <= 0.7:
        return "range_compression"
    return "range_normal"


def build_observations(candles: list[dict], symbol: str) -> list[dict]:
    parsed=[]
    for row in candles:
        try:
            stamp=datetime.fromisoformat(str(row["timestamp"]).replace("Z","+00:00"))
            if stamp.tzinfo is None:
                continue
            stamp=stamp.astimezone(IST)
            values={k:float(row[k]) for k in ("open","high","low","close","volume")}
            if not all(isfinite(value) for value in values.values()):
                continue
            if min(values["open"],values["high"],values["low"],values["close"])<=0 or values["volume"]<0 or values["high"]<max(values["open"],values["close"],values["low"]) or values["low"]>min(values["open"],values["close"]):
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
        seen_opening_sides=set()
        for i in range(3,len(items)-HORIZON):
            stamp,bar=items[i]
            future=items[i+HORIZON]
            if any((items[j+1][0]-items[j][0])!=timedelta(minutes=5) for j in range(max(0,i-20),i)):
                continue
            if any((items[j+1][0]-items[j][0])!=timedelta(minutes=5) for j in range(i,i+HORIZON)):
                continue
            if future[0].date()!=day or bar["close"]<=0: continue
            prev=items[i-1][1]
            labels=classify_candle(prev,bar,[x[1] for x in items[max(0,i-5):i]])
            forward_returns={f"forward_{h}bar_return_pct":(items[i+h][1]["close"]/bar["close"]-1)*100 for h in HORIZONS}
            ret=forward_returns["forward_3bar_return_pct"]
            context=market_context(items,i)
            trend_context=context.split("|",1)[0]
            minute=stamp.hour*60+stamp.minute
            time_bucket=f"{(minute-555)//30:02d}"
            volatility=volatility_context(items,i)
            prior_volume_values=[float(x[1]["volume"]) for x in items[max(0,i-20):i]]
            prior_volume_mean=mean(prior_volume_values) if prior_volume_values else 0.0
            relative_volume=(float(bar["volume"])/prior_volume_mean) if prior_volume_mean>0 else None
            if relative_volume is None:
                relative_volume_band="volume_unknown"
            elif len(prior_volume_values)<20:
                relative_volume_band="volume_insufficient"
            elif relative_volume<0.8:
                relative_volume_band="volume_low"
            elif relative_volume<1.5:
                relative_volume_band="volume_normal"
            else:
                relative_volume_band="volume_high"
            opening=items[:3]
            opening_high=max(x[1]["high"] for x in opening)
            opening_low=min(x[1]["low"] for x in opening)
            false_breakout_type=None
            opening_range_event_type=None
            broke_up=bar["high"]>opening_high
            broke_down=bar["low"]<opening_low
            if broke_up and broke_down:
                # Two-sided sweeps are ambiguous; consume both first-break attempts but do not label a direction.
                seen_opening_sides.update(("up","down"))
                opening_range_event_type="two_sided_opening_range_sweep"
            elif broke_up and "up" not in seen_opening_sides:
                seen_opening_sides.add("up")
                opening_range_event_type=("confirmed_upside_breakout" if bar["close"]>opening_high
                                          else "failed_upside_breakout")
                if opening_range_event_type=="failed_upside_breakout":
                    false_breakout_type=opening_range_event_type
            elif broke_down and "down" not in seen_opening_sides:
                seen_opening_sides.add("down")
                opening_range_event_type=("confirmed_downside_breakout" if bar["close"]<opening_low
                                          else "failed_downside_breakout")
                if opening_range_event_type=="failed_downside_breakout":
                    false_breakout_type=opening_range_event_type
            base={"symbol":symbol,"date":day.isoformat(),"timestamp":stamp.isoformat(),"time_bucket":time_bucket,"context":context,"trend_context":trend_context,"volatility_context":volatility,"relative_volume_ratio":round(relative_volume,4) if relative_volume is not None else None,"relative_volume_band":relative_volume_band,"candle_structure":classify_candle_structure(bar),"false_breakout_type":false_breakout_type,"opening_range_event_type":opening_range_event_type,**forward_returns}
            observations.append({**base,"pattern":"__baseline__"})
            for label in labels:
                observations.append({**base,"pattern":label,"pattern_context":label+"|"+context,"pattern_trend_context":label+"|"+trend_context,"pattern_volatility_context":label+"|"+volatility})
    return observations


def summarize_groups(observations: list[dict], key: str, cutoff: str,
                     return_key: str = "forward_3bar_return_pct") -> list[dict]:
    output=[]
    eligible=[x for x in observations if key in x]
    for group in sorted({x[key] for x in eligible}):
        train=[x[return_key] for x in eligible if x[key]==group and x["date"]<cutoff]
        test=[x[return_key] for x in eligible if x[key]==group and x["date"]>=cutoff]
        if not train and not test: continue
        train_by_day=defaultdict(list)
        test_by_day=defaultdict(list)
        for item in eligible:
            if item[key]==group:
                target=train_by_day if item["date"]<cutoff else test_by_day
                target[item["date"]].append(item[return_key])
        train_session_means=[mean(values) for values in train_by_day.values()]
        test_session_means=[mean(values) for values in test_by_day.values()]
        row={key:group,"train_n":len(train),"test_n":len(test),
             "train_sessions_n":len(train_session_means),"test_sessions_n":len(test_session_means),
             "test_sample_quality":"LOW" if len(test)<30 or len(test_session_means)<5 else "INITIAL"}
        for name,vals in (("train",train),("test",test)):
            if vals:
                row[name+"_mean_pct"]=round(mean(vals),4)
                row[name+"_median_pct"]=round(median(vals),4)
                row[name+"_positive_rate_pct"]=round(sum(v>0 for v in vals)/len(vals)*100,2)
        if test_session_means:
            row["test_session_mean_pct"]=round(mean(test_session_means),4)
        if len(test_session_means)>=2:
            session_mean=mean(test_session_means)
            degrees_freedom=len(test_session_means)-1
            critical=T_CRITICAL_95.get(degrees_freedom,1.96)
            margin=critical*stdev(test_session_means)/(len(test_session_means)**0.5)
            row["test_session_ci95_low_pct"]=round(session_mean-margin,4)
            row["test_session_ci95_high_pct"]=round(session_mean+margin,4)
        output.append(row)
    return output


def sign_test_p_value(differences: list[float]) -> float | None:
    nonzero=[value for value in differences if abs(value)>1e-12]
    n=len(nonzero)
    if n==0:
        return None
    positives=sum(value>0 for value in nonzero)
    tail=min(positives,n-positives)
    probability=sum(comb(n,k) for k in range(tail+1))/(2**n)
    return min(1.0,2*probability)


def apply_benjamini_hochberg(result_rows: list[dict]) -> None:
    """Apply BH correction across all stock x candle-pattern holdout hypotheses."""
    hypotheses=[]
    for result in result_rows:
        research=result.get("research",{})
        horizon_rows=research.get("horizon_patterns",[])
        tested_rows=horizon_rows if horizon_rows else research.get("patterns",[])
        for row in tested_rows:
            p=row.get("test_sign_p_value")
            if p is not None:
                hypotheses.append((p,row))
    hypotheses.sort(key=lambda item:item[0])
    total=len(hypotheses)
    running=1.0
    for rank in range(total,0,-1):
        p,row=hypotheses[rank-1]
        running=min(running,p*total/rank)
        row["test_sign_fdr_q_value"]=round(min(1.0,running),6)


def add_paired_baseline(rows: list[dict], group_key: str, pattern_rows: list[dict],
                       baseline_rows: list[dict], cutoff: str,
                       return_key: str = "forward_3bar_return_pct",
                       match_control_group: bool = False) -> None:
    """Compare each event with same-session/time-bucket controls, excluding itself."""
    for split_name, is_train in (("train", True), ("test", False)):
        baseline_by_day_bucket=defaultdict(list)
        baseline_by_day=defaultdict(list)
        for item in baseline_rows:
            if (item["date"]<cutoff) == is_train:
                baseline_by_day[item["date"]].append(item)
                if item.get("time_bucket") is not None:
                    baseline_by_day_bucket[(item["date"],item["time_bucket"])].append(item)
        for row in rows:
            matched_by_day=defaultdict(list)
            for item in pattern_rows:
                if item.get(group_key)!=row[group_key] or ((item["date"]<cutoff) != is_train):
                    continue
                day=item["date"]
                if item.get("time_bucket") is not None:
                    controls=baseline_by_day_bucket.get((day,item["time_bucket"]),[])
                else:
                    controls=baseline_by_day.get(day,[])
                # Exclude the exact event observation. Timestamp is the stable event key;
                # object identity is a safe fallback for in-memory baseline cohorts.
                event_stamp=item.get("timestamp")
                controls=[control for control in controls
                          if not ((event_stamp is not None and control.get("timestamp")==event_stamp)
                                  or (event_stamp is None and control is item))]
                if not controls and item.get("time_bucket") is not None:
                    controls=baseline_by_day.get(day,[])
                    controls=[control for control in controls
                              if not ((event_stamp is not None and control.get("timestamp")==event_stamp)
                                      or (event_stamp is None and control is item))]
                if match_control_group:
                    controls=[control for control in controls if control.get(group_key)==row[group_key]]
                if controls:
                    control_mean=mean(x[return_key] for x in controls)
                    matched_by_day[day].append(item[return_key]-control_mean)
            paired_differences=[mean(values) for values in matched_by_day.values() if values]
            row[split_name+"_paired_excess_sessions_n"]=len(paired_differences)
            if split_name=="test":
                nonzero=[value for value in paired_differences if abs(value)>1e-12]
                row["test_paired_positive_sessions_n"]=sum(value>0 for value in nonzero)
                row["test_paired_negative_sessions_n"]=sum(value<0 for value in nonzero)
                row["test_sign_p_value"]=round(sign_test_p_value(paired_differences),6) if nonzero else None
            if paired_differences:
                row[split_name+"_paired_excess_mean_pct"]=round(mean(paired_differences),4)
            if split_name=="test" and len(paired_differences)>=2:
                degrees_freedom=len(paired_differences)-1
                critical=T_CRITICAL_95.get(degrees_freedom,1.96)
                margin=critical*stdev(paired_differences)/(len(paired_differences)**0.5)
                center=mean(paired_differences)
                row["test_paired_excess_ci95_low_pct"]=round(center-margin,4)
                row["test_paired_excess_ci95_high_pct"]=round(center+margin,4)


def summarize_horizons(observations: list[dict], cutoff: str) -> list[dict]:
    """Evaluate pattern associations at 5/10/15/30-minute horizons."""
    pattern_rows=[x for x in observations if x.get("pattern")!="__baseline__"]
    baseline_rows=[x for x in observations if x.get("pattern")=="__baseline__"]
    output=[]
    for horizon in HORIZONS:
        return_key=f"forward_{horizon}bar_return_pct"
        # Older/synthetic fixtures may contain only the original 15-minute field.
        # Do not manufacture missing-horizon rows or fail legacy summary tests.
        if not any(return_key in item for item in pattern_rows):
            continue
        rows=summarize_groups(pattern_rows,"pattern",cutoff,return_key)
        add_paired_baseline(rows,"pattern",pattern_rows,baseline_rows,cutoff,return_key)
        for row in rows:
            row["horizon_bars"]=horizon
            row["horizon_minutes"]=horizon*5
        output.extend(rows)
    return output


def summarize_horizon_contexts(observations: list[dict], cutoff: str) -> list[dict]:
    """Exploratory raw-return cohorts split by candle pattern, trend regime and horizon."""
    pattern_rows=[x for x in observations if x.get("pattern")!="__baseline__" and "pattern_trend_context" in x]
    output=[]
    for horizon in HORIZONS:
        return_key=f"forward_{horizon}bar_return_pct"
        if not any(return_key in item for item in pattern_rows):
            continue
        rows=summarize_groups(pattern_rows,"pattern_trend_context",cutoff,return_key)
        for row in rows:
            row["horizon_bars"]=horizon
            row["horizon_minutes"]=horizon*5
        output.extend(rows)
    return output


def summarize_horizon_volatility_contexts(observations: list[dict], cutoff: str) -> list[dict]:
    """Exploratory pattern cohorts split by range expansion/compression and horizon."""
    pattern_rows=[x for x in observations if x.get("pattern")!="__baseline__" and "pattern_volatility_context" in x]
    output=[]
    for horizon in HORIZONS:
        return_key=f"forward_{horizon}bar_return_pct"
        if not any(return_key in item for item in pattern_rows):
            continue
        rows=summarize_groups(pattern_rows,"pattern_volatility_context",cutoff,return_key)
        for row in rows:
            row["horizon_bars"]=horizon
            row["horizon_minutes"]=horizon*5
        output.extend(rows)
    return output


def _directional_false_breakout_rows(observations: list[dict], return_key: str,
                                      event_type: str | None = None) -> tuple[list[dict], list[dict]]:
    """Orient failed-upside events short and failed-downside events long."""
    sign_by_type={"failed_upside_breakout":-1.0,"failed_downside_breakout":1.0}
    events=[]
    controls=[]
    for item in observations:
        kind=item.get("opening_range_event_type") or item.get("false_breakout_type")
        if event_type is not None:
            if item.get("pattern")=="__baseline__" and kind is None:
                sign=sign_by_type[event_type]
                controls.append({**item,"false_breakout_type":event_type,
                                 "directional_return_pct":sign*float(item[return_key])})
            elif kind==event_type and item.get("pattern")=="__baseline__":
                sign=sign_by_type[kind]
                events.append({**item,"false_breakout_type":kind,
                               "directional_return_pct":sign*float(item[return_key])})
        elif kind in sign_by_type and item.get("pattern")=="__baseline__":
            events.append({**item,"false_breakout_type":kind,
                           "directional_return_pct":sign_by_type[kind]*float(item[return_key])})
    return events,controls


def summarize_false_breakouts(observations: list[dict], cutoff: str) -> list[dict]:
    """Study opening-range wick rejections; event is known at the signal candle close."""
    events=[x for x in observations if x.get("pattern")=="__baseline__" and x.get("false_breakout_type") in {
        "failed_upside_breakout","failed_downside_breakout"}]
    baseline=[x for x in observations if x.get("pattern")=="__baseline__"]
    output=[]
    for horizon in HORIZONS:
        return_key=f"forward_{horizon}bar_return_pct"
        if not any(return_key in row for row in events):
            continue
        rows=summarize_groups(events,"false_breakout_type",cutoff,return_key)
        add_paired_baseline(rows,"false_breakout_type",events,baseline,cutoff,return_key)
        directional_events=[]
        directional_baseline=[]
        for kind in ("failed_upside_breakout","failed_downside_breakout"):
            kind_events,kind_controls=_directional_false_breakout_rows(observations,return_key,kind)
            directional_events.extend(kind_events)
            directional_baseline.extend(kind_controls)
        directional_rows=summarize_groups(directional_events,"false_breakout_type",cutoff,"directional_return_pct")
        add_paired_baseline(directional_rows,"false_breakout_type",directional_events,
                            directional_baseline,cutoff,"directional_return_pct",match_control_group=True)
        directional_map={row["false_breakout_type"]:row for row in directional_rows}
        for row in rows:
            directional=directional_map.get(row["false_breakout_type"],{})
            for key in ("train_mean_pct","test_mean_pct","test_median_pct",
                        "test_positive_rate_pct","test_session_mean_pct",
                        "test_session_ci95_low_pct","test_session_ci95_high_pct",
                        "test_paired_excess_mean_pct","test_paired_excess_ci95_low_pct",
                        "test_paired_excess_ci95_high_pct","test_paired_positive_sessions_n",
                        "test_paired_negative_sessions_n","test_sign_p_value"):
                if key in directional:
                    row["directional_"+key]=directional[key]
            row["directional_trade_side"]="SHORT" if row["false_breakout_type"]=="failed_upside_breakout" else "LONG"
            row["horizon_bars"]=horizon
            row["horizon_minutes"]=horizon*5
            row["definition"]="Current candle trades beyond the first 15-minute opening-range boundary but closes back inside; no future bars used to label the event. Directional return assumes short after failed upside and long after failed downside, with no execution model."
        output.extend(rows)
    return output


def summarize_opening_range_breakouts(observations: list[dict], cutoff: str) -> list[dict]:
    """Compare first failed and confirmed opening-range breaks using directional returns."""
    sign_by_type={
        "failed_upside_breakout":-1.0,
        "failed_downside_breakout":1.0,
        "confirmed_upside_breakout":1.0,
        "confirmed_downside_breakout":-1.0,
    }
    output=[]
    for horizon in HORIZONS:
        return_key=f"forward_{horizon}bar_return_pct"
        if not any(return_key in item for item in observations):
            continue
        events=[]
        controls=[]
        for kind,sign in sign_by_type.items():
            for item in observations:
                if item.get("pattern")!="__baseline__" or return_key not in item:
                    continue
                event_kind=item.get("opening_range_event_type") or item.get("false_breakout_type")
                if event_kind==kind:
                    events.append({**item,"false_breakout_type":kind,
                                   "directional_return_pct":sign*float(item[return_key])})
                elif event_kind is None:
                    controls.append({**item,"false_breakout_type":kind,
                                     "directional_return_pct":sign*float(item[return_key])})
        if not events:
            continue
        rows=summarize_groups(events,"false_breakout_type",cutoff,"directional_return_pct")
        add_paired_baseline(rows,"false_breakout_type",events,controls,cutoff,
                            "directional_return_pct",match_control_group=True)
        for row in rows:
            kind=row["false_breakout_type"]
            row["directional_trade_side"]="LONG" if kind in {
                "failed_downside_breakout","confirmed_upside_breakout"} else "SHORT"
            row["horizon_bars"]=horizon
            row["horizon_minutes"]=horizon*5
            row["definition"]="Only the first opening-range boundary breach per direction per session is classified. Confirmed means candle closes beyond the boundary; failed means it closes back inside. Two-sided sweeps are excluded. Directional returns start at event-candle close and are descriptive, not executable."
        output.extend(rows)
    return output


def summarize_false_breakout_volume_context(observations: list[dict], cutoff: str) -> list[dict]:
    """Directional false-breakout cohorts split by prior-20-bar relative-volume band."""
    output=[]
    for horizon in HORIZONS:
        return_key=f"forward_{horizon}bar_return_pct"
        if not any(x.get("false_breakout_type") in {"failed_upside_breakout","failed_downside_breakout"}
                   and return_key in x for x in observations):
            continue
        events=[]
        controls=[]
        for kind in ("failed_upside_breakout","failed_downside_breakout"):
            directional,matched_controls=_directional_false_breakout_rows(observations,return_key,kind)
            events.extend(directional)
            controls.extend(matched_controls)
        for item in events:
            item["false_breakout_volume_group"]=item["false_breakout_type"]+"|"+item.get("relative_volume_band","volume_unknown")
        for item in controls:
            item["false_breakout_volume_group"]=item["false_breakout_type"]+"|"+item.get("relative_volume_band","volume_unknown")
        rows=summarize_groups(events,"false_breakout_volume_group",cutoff,"directional_return_pct")
        add_paired_baseline(rows,"false_breakout_volume_group",events,controls,cutoff,"directional_return_pct",match_control_group=True)
        for row in rows:
            row["horizon_bars"]=horizon
            row["horizon_minutes"]=horizon*5
            row["directional_return_definition"]="SHORT for failed upside; LONG for failed downside."
            row["volume_definition"]="Current completed 5-minute volume divided by mean volume of prior 20 completed bars; bands <0.8, 0.8–1.5, and >=1.5."
        output.extend(rows)
    return output


def summarize(observations: list[dict]) -> dict:
    days=sorted({x["date"] for x in observations})
    if len(days)<5:
        return {"status":"INSUFFICIENT_HISTORY","sessions":len(days),"patterns":[],"contextual_patterns":[]}
    split=max(1,min(len(days)-1,int(len(days)*0.7)))
    cutoff=days[split]
    baseline_rows=[x for x in observations if x.get("pattern")=="__baseline__"]
    pattern_rows=[x for x in observations if x.get("pattern")!="__baseline__"]
    baseline_summary=summarize_groups(baseline_rows,"pattern",cutoff)
    baseline=baseline_summary[0] if baseline_summary else None
    patterns=summarize_groups(pattern_rows,"pattern",cutoff)
    contexts=summarize_groups(pattern_rows,"pattern_context",cutoff)
    market_contexts=summarize_groups(baseline_rows,"context",cutoff)
    candle_structures=summarize_groups(baseline_rows,"candle_structure",cutoff)
    add_paired_baseline(patterns,"pattern",pattern_rows,baseline_rows,cutoff)
    add_paired_baseline(contexts,"pattern_context",pattern_rows,baseline_rows,cutoff)
    add_paired_baseline(market_contexts,"context",baseline_rows,baseline_rows,cutoff)
    add_paired_baseline(candle_structures,"candle_structure",baseline_rows,baseline_rows,cutoff)
    return {"status":"RESEARCH_ONLY","sessions":len(days),"train_through":days[split-1],"test_from":cutoff,
            "horizon":"next 3 consecutive 5-minute candles",
            "unconditional_baseline":baseline,
            "patterns":patterns,
            "horizon_patterns":summarize_horizons(observations,cutoff),
            "horizon_contexts":summarize_horizon_contexts(observations,cutoff),
            "horizon_volatility_contexts":summarize_horizon_volatility_contexts(observations,cutoff),
            "false_breakouts":summarize_false_breakouts(observations,cutoff),
            "opening_range_breakouts":summarize_opening_range_breakouts(observations,cutoff),
            "false_breakout_volume_contexts":summarize_false_breakout_volume_context(observations,cutoff),
            "market_contexts":market_contexts,
            "candle_structures":candle_structures,
            "contextual_patterns":contexts}


def build_cross_symbol_summary(result_rows: list[dict], q_threshold: float = 0.05) -> dict:
    """Summarize globally FDR-corrected horizon findings without turning them into signals."""
    tested = []
    for result in result_rows:
        research = result.get("research", {})
        for row in research.get("horizon_patterns", []):
            if row.get("test_sign_p_value") is not None:
                tested.append({**row, "symbol": result.get("symbol")})
    significant = [row for row in tested
                   if row.get("test_sign_fdr_q_value") is not None
                   and float(row["test_sign_fdr_q_value"]) < q_threshold
                   and row.get("test_paired_excess_mean_pct") is not None]
    by_horizon = {}
    for horizon in HORIZONS:
        group = [row for row in tested if row.get("horizon_bars") == horizon]
        selected = [row for row in significant if row.get("horizon_bars") == horizon]
        by_horizon[str(horizon * 5) + "m"] = {
            "hypotheses_tested": len(group),
            "significant_cohorts": len(selected),
            "positive_excess_cohorts": sum(float(row["test_paired_excess_mean_pct"]) > 0 for row in selected),
            "negative_excess_cohorts": sum(float(row["test_paired_excess_mean_pct"]) < 0 for row in selected),
            "median_holdout_sessions": round(median([row.get("test_paired_excess_sessions_n", 0) for row in group]), 1) if group else None,
        }
    by_pattern = {}
    for pattern in sorted({row.get("pattern") for row in tested}):
        group = [row for row in tested if row.get("pattern") == pattern]
        selected = [row for row in significant if row.get("pattern") == pattern]
        by_symbol = defaultdict(list)
        for row in selected:
            by_symbol[row.get("symbol")].append(float(row["test_paired_excess_mean_pct"]))
        repeated = [values for values in by_symbol.values() if len(values) >= 2]
        by_pattern[pattern] = {
            "hypotheses_tested": len(group),
            "significant_cohorts": len(selected),
            "positive_excess_cohorts": sum(float(row["test_paired_excess_mean_pct"]) > 0 for row in selected),
            "negative_excess_cohorts": sum(float(row["test_paired_excess_mean_pct"]) < 0 for row in selected),
            "mean_significant_paired_excess_pct": round(mean([float(row["test_paired_excess_mean_pct"]) for row in selected]), 4) if selected else None,
            "symbols_with_repeat_significance": len(repeated),
            "repeat_sign_consistent_symbols": sum(
                all(value > 0 for value in values) or all(value < 0 for value in values)
                for values in repeated
            ),
        }
    examples = sorted(significant, key=lambda row: (float(row["test_sign_fdr_q_value"]), -abs(float(row["test_paired_excess_mean_pct"]))))[:20]
    return {
        "status": "RESEARCH_ONLY",
        "fdr_q_threshold": q_threshold,
        "hypotheses_tested": len(tested),
        "significant_cohorts": len(significant),
        "not_significant_cohorts": len(tested) - len(significant),
        "holdout_session_count_range": [
            min((int(row.get("test_paired_excess_sessions_n", 0)) for row in significant), default=0),
            max((int(row.get("test_paired_excess_sessions_n", 0)) for row in significant), default=0),
        ],
        "by_horizon": by_horizon,
        "by_pattern": by_pattern,
        "strongest_examples": [{
            "symbol": row.get("symbol"),
            "pattern": row.get("pattern"),
            "horizon_minutes": row.get("horizon_minutes"),
            "paired_excess_mean_pct": row.get("test_paired_excess_mean_pct"),
            "fdr_q_value": row.get("test_sign_fdr_q_value"),
            "event_count": row.get("test_n"),
            "holdout_sessions": row.get("test_paired_excess_sessions_n"),
        } for row in examples],
        "interpretation": "FDR-screened historical associations only. The 5/10/15/30-minute horizons overlap, symbols are correlated, and holdout samples cover a short regime window. Significance is not a probability of profit, causal effect, tradable edge, or net-of-cost return.",
    }


def main():
    config=json.loads(WATCHLIST.read_text())
    symbols=[x["symbol"] if isinstance(x,dict) else x for x in config.get("symbols",[])]
    all_results=[]
    for symbol in symbols:
        try:
            candles=fetch_historical_intraday_candles(symbol)
            obs=build_observations(candles,symbol)
            all_results.append({"symbol":symbol,"provider":"Yahoo Finance unofficial; not exchange-licensed","candles":len(candles),"observations":sum(1 for row in obs if row.get("pattern")!="__baseline__"),"baseline_observations":sum(1 for row in obs if row.get("pattern")=="__baseline__"),"research":summarize(obs)})
        except Exception as exc:
            all_results.append({"symbol":symbol,"provider":"Yahoo Finance unofficial; not exchange-licensed","error":type(exc).__name__,"research":{"status":"UNAVAILABLE","patterns":[],"contextual_patterns":[]}})
    apply_benjamini_hochberg(all_results)
    # Keep the existing 15-minute summary's q-value synchronized with its
    # corresponding member of the larger horizon-wide testing family.
    for result in all_results:
        research=result.get("research",{})
        by_pattern={row.get("pattern"):row for row in research.get("horizon_patterns",[]) if row.get("horizon_bars")==3}
        for row in research.get("patterns",[]):
            match=by_pattern.get(row.get("pattern"))
            if match is not None and "test_sign_fdr_q_value" in match:
                row["test_sign_fdr_q_value"]=match["test_sign_fdr_q_value"]
    cross_symbol_summary=build_cross_symbol_summary(all_results)
    OUTPUT.write_text(json.dumps({"generated_at":datetime.now(IST).isoformat(),"mode":"HISTORICAL_CANDLE_CONTEXT_RESEARCH","cross_symbol_summary":cross_symbol_summary,"multiple_testing":"Exact two-sided session-level sign tests; Benjamini-Hochberg FDR applied across all available stock x candle-pattern x horizon holdout tests (5, 10, 15 and 30 minutes). Trend-stratified horizon cohorts are exploratory raw-return summaries and are not included as independent discoveries. Screening correction, not proof of predictability.","warning":"Descriptive historical cohorts, not predictive probabilities. Forward horizons are 5, 10, 15 and 30 minutes. Context buckets use trailing EMA9/EMA20, session VWAP and current volume versus prior 20 bars. Opening-range research uses the first 15-minute high/low and records only the first boundary breach per side from 09:30 onward; two-sided sweeps are excluded. Relative-volume confirmation is marked insufficient until 20 prior completed bars exist. Confirmed breaks close outside the range; failed breaks close back inside. Directional horizon returns begin at the event candle close and are not executable trade returns. Trend-stratified horizon cohorts show raw returns and are exploratory; they are not paired-control estimates. Approximate 95% intervals use session-level means and a small-sample t critical value to reduce within-session dependence. Paired excess compares each event with other unconditional baseline observations in the same session and 30-minute time-of-day bucket, explicitly excluding the event itself; if no same-bucket controls remain, it falls back to other observations in that session. These are not formal proof. Many patterns and contexts are tested, so multiple-comparison bias is possible. Yahoo intraday history is unofficial and may be incomplete. Returns exclude fees, spread, slippage and market impact. Small samples are not evidence of an edge.","results":all_results},indent=2)+"\n")

if __name__=="__main__": main()
