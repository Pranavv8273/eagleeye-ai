import unittest
from candle_research import classify_candle, classify_candle_structure, build_observations, summarize, market_context, sign_test_p_value, apply_benjamini_hochberg, summarize_horizons, summarize_horizon_contexts, build_cross_symbol_summary

class CandleResearchTests(unittest.TestCase):
    def test_doji_classification(self):
        bar={"open":100,"high":101,"low":99,"close":100.05,"volume":100}
        self.assertIn("doji",classify_candle(None,bar,[]))

    def test_hammer_classification(self):
        bar={"open":100.8,"high":101,"low":98,"close":100.9,"volume":100}
        self.assertIn("hammer",classify_candle(None,bar,[]))

    def test_observations_do_not_cross_overnight(self):
        from datetime import datetime,timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(28):
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":100,"high":101,"low":99,"close":100.01,"volume":100})
        obs=build_observations(rows,"TEST")
        self.assertTrue(obs)
        self.assertTrue(all(x["date"]=="2026-12-01" for x in obs))

    def test_summarize_uses_chronological_holdout(self):
        obs=[]
        for day in range(1,11):
            obs.append({"date":f"2026-12-{day:02d}","pattern":"doji","forward_3bar_return_pct":float(day-5)})
        result=summarize(obs)
        self.assertEqual(result["status"],"RESEARCH_ONLY")
        self.assertLess(result["train_through"],result["test_from"])
        self.assertEqual(result["patterns"][0]["train_n"],7)
        self.assertEqual(result["patterns"][0]["test_n"],3)

    def test_context_labels_include_trend_vwap_and_relative_volume(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(35):
            price=100+i*0.2
            rows.append((start+timedelta(minutes=5*i),{"open":price-0.05,"high":price+0.1,"low":price-0.1,"close":price,"volume":100}))
        context=market_context(rows,34)
        self.assertIn("trend_up",context)
        self.assertIn("above_vwap",context)
        self.assertIn("relvol_normal",context)

    def test_contextual_groups_are_kept_separate_from_pattern_groups(self):
        obs=[]
        for day in range(1,11):
            obs.append({"date":f"2026-12-{day:02d}","pattern":"hammer","context":"trend_up|above_vwap|relvol_high","pattern_context":"hammer|trend_up|above_vwap|relvol_high","forward_3bar_return_pct":float(day-5)})
        result=summarize(obs)
        self.assertEqual(result["contextual_patterns"][0]["pattern_context"],"hammer|trend_up|above_vwap|relvol_high")
        self.assertEqual(result["contextual_patterns"][0]["test_n"],3)

    def test_summary_reports_session_clustered_uncertainty(self):
        obs=[]
        for day in range(1,11):
            for event in range(4):
                obs.append({"date":f"2026-12-{day:02d}","pattern":"hammer",
                            "forward_3bar_return_pct":float(day-5)+event*0.01})
        row=summarize(obs)["patterns"][0]
        self.assertEqual(row["test_sessions_n"],3)
        self.assertIn("test_session_ci95_low_pct",row)
        self.assertIn("test_session_ci95_high_pct",row)
        self.assertLess(row["test_session_ci95_low_pct"],row["test_session_ci95_high_pct"])
        half_width=(row["test_session_ci95_high_pct"]-row["test_session_ci95_low_pct"])/2
        self.assertGreater(half_width,1.96/(3**0.5))

    def test_build_observations_keeps_unconditional_baseline_rows(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(28):
            stamp=start+timedelta(minutes=5*i)
            price=100+(i%3)*0.01
            rows.append({"timestamp":stamp.isoformat(),"open":price,"high":price+0.5,
                         "low":price-0.5,"close":price+0.01,"volume":100})
        obs=build_observations(rows,"TEST")
        baseline=[x for x in obs if x["pattern"]=="__baseline__"]
        self.assertEqual(len(baseline),19)

    def test_pattern_results_are_compared_with_unconditional_baseline(self):
        obs=[]
        for day in range(1,11):
            value=float(day-5)
            obs.append({"date":f"2026-12-{day:02d}","pattern":"__baseline__","forward_3bar_return_pct":0.0})
            obs.append({"date":f"2026-12-{day:02d}","pattern":"hammer","forward_3bar_return_pct":value})
        result=summarize(obs)
        self.assertEqual(result["unconditional_baseline"]["test_mean_pct"],0.0)
        self.assertEqual(result["unconditional_baseline"]["test_sessions_n"],3)
        self.assertEqual(result["patterns"][0]["test_sessions_n"],3)
        self.assertEqual(result["patterns"][0]["train_paired_excess_mean_pct"],-1.0)
        self.assertEqual(result["patterns"][0]["train_paired_excess_sessions_n"],7)
        self.assertEqual(result["patterns"][0]["test_paired_excess_mean_pct"],4.0)
        self.assertEqual(result["patterns"][0]["test_paired_excess_sessions_n"],3)
        self.assertIn("test_paired_excess_ci95_low_pct",result["patterns"][0])
        self.assertIn("test_paired_excess_ci95_high_pct",result["patterns"][0])



    def test_market_context_cohorts_are_summarized_independently(self):
        obs=[]
        for day in range(1,11):
            obs.append({"date":f"2026-12-{day:02d}","pattern":"__baseline__",
                        "context":"trend_up|above_vwap|relvol_high",
                        "forward_3bar_return_pct":float(day-5)})
            obs.append({"date":f"2026-12-{day:02d}","pattern":"__baseline__",
                        "context":"trend_up|above_vwap|relvol_high",
                        "forward_3bar_return_pct":float(day-3)})
            obs.append({"date":f"2026-12-{day:02d}","pattern":"hammer",
                        "context":"trend_up|above_vwap|relvol_high",
                        "pattern_context":"hammer|trend_up|above_vwap|relvol_high",
                        "forward_3bar_return_pct":float(day-4)})
        result=summarize(obs)
        self.assertEqual(result["market_contexts"][0]["context"],"trend_up|above_vwap|relvol_high")
        self.assertEqual(result["market_contexts"][0]["test_n"],6)
        # Each baseline observation is compared only with the other same-session
        # observation. The two leave-one-out differences cancel at the session level.
        self.assertEqual(result["market_contexts"][0]["test_paired_excess_sessions_n"],3)
        self.assertEqual(result["market_contexts"][0]["test_paired_excess_mean_pct"],0.0)

    def test_context_is_rejected_when_recent_history_has_a_gap(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(28):
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":100,"high":101,"low":99,"close":100.01,"volume":100})
        del rows[10]
        obs=build_observations(rows,"TEST")
        baseline=[x for x in obs if x["pattern"]=="__baseline__"]
        self.assertEqual(len(baseline),1)
        self.assertEqual(baseline[0]["timestamp"],(start+timedelta(minutes=15)).isoformat())


    def test_candle_structure_uses_body_and_close_location(self):
        bullish={"open":99.1,"high":101,"low":99,"close":100.9,"volume":100}
        bearish={"open":100.9,"high":101,"low":99,"close":99.1,"volume":100}
        indecision={"open":100,"high":101,"low":99,"close":100.1,"volume":100}
        self.assertEqual(classify_candle_structure(bullish),"bullish_control_close")
        self.assertEqual(classify_candle_structure(bearish),"bearish_control_close")
        self.assertEqual(classify_candle_structure(indecision),"indecision_small_body")

    def test_candle_structure_cohorts_are_reported_separately(self):
        obs=[]
        for day in range(1,11):
            obs.append({"date":f"2026-12-{day:02d}","pattern":"__baseline__",
                        "candle_structure":"bullish_control_close",
                        "forward_3bar_return_pct":float(day-5)})
        result=summarize(obs)
        self.assertEqual(result["candle_structures"][0]["candle_structure"],"bullish_control_close")
        self.assertEqual(result["candle_structures"][0]["test_n"],3)


    def test_historical_research_discards_non_finite_candles(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(28):
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":100,"high":101,"low":99,"close":100.01,"volume":100})
        rows[10]["close"]=float("nan")
        obs=build_observations(rows,"TEST")
        baseline=[x for x in obs if x["pattern"]=="__baseline__"]
        self.assertEqual(len(baseline),1)
        self.assertEqual(baseline[0]["timestamp"],(start+timedelta(minutes=15)).isoformat())

    def test_historical_research_rejects_timezone_naive_timestamps(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime(2026,12,1,9,15)
        for i in range(28):
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":100,"high":101,"low":99,"close":100.01,"volume":100})
        obs=build_observations(rows,"TEST")
        self.assertFalse(obs)


    def test_time_of_day_matched_baseline_ignores_other_intraday_buckets(self):
        obs=[]
        for day in range(1,11):
            date=f"2026-12-{day:02d}"
            obs.extend([
                {"date":date,"pattern":"__baseline__","time_bucket":"A","forward_3bar_return_pct":1.0},
                {"date":date,"pattern":"__baseline__","time_bucket":"B","forward_3bar_return_pct":100.0},
                {"date":date,"pattern":"hammer","time_bucket":"A","forward_3bar_return_pct":2.0},
            ])
        row=summarize(obs)["patterns"][0]
        self.assertAlmostEqual(row["train_paired_excess_mean_pct"],1.0)
        self.assertAlmostEqual(row["test_paired_excess_mean_pct"],1.0)

    def test_paired_baseline_excludes_the_pattern_event_itself(self):
        obs=[]
        for day in range(1,11):
            date=f"2026-12-{day:02d}"
            stamp=f"{date}T10:00:00+05:30"
            # The pattern event's own return is deliberately extreme and must not
            # enter its control mean. The other same-bucket observation is the control.
            obs.extend([
                {"date":date,"timestamp":stamp,"time_bucket":"01","pattern":"__baseline__",
                 "forward_3bar_return_pct":10.0},
                {"date":date,"timestamp":f"{date}T10:05:00+05:30","time_bucket":"01",
                 "pattern":"__baseline__","forward_3bar_return_pct":1.0},
                {"date":date,"timestamp":stamp,"time_bucket":"01","pattern":"hammer",
                 "forward_3bar_return_pct":10.0},
            ])
        row=summarize(obs)["patterns"][0]
        self.assertAlmostEqual(row["test_paired_excess_mean_pct"],9.0)

    def test_market_context_does_not_invent_downtrend_before_30_bars(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(21):
            price=100+i*0.1
            rows.append((start+timedelta(minutes=5*i),{"open":price,"high":price+0.1,"low":price-0.1,"close":price,"volume":100}))
        self.assertIn("trend_unknown",market_context(rows,20))


    def test_exact_session_sign_test(self):
        self.assertAlmostEqual(sign_test_p_value([1.0]*10),2/1024)
        self.assertAlmostEqual(sign_test_p_value([1.0,-1.0]),1.0)
        self.assertIsNone(sign_test_p_value([0.0,0.0]))

    def test_benjamini_hochberg_adjustment_is_monotone_and_global(self):
        rows=[
            {"research":{"patterns":[{"pattern":"a","test_sign_p_value":0.01},{"pattern":"b","test_sign_p_value":0.04}]}},
            {"research":{"patterns":[{"pattern":"c","test_sign_p_value":0.03}]}}
        ]
        apply_benjamini_hochberg(rows)
        values=[p["test_sign_fdr_q_value"] for result in rows for p in result["research"]["patterns"]]
        self.assertEqual(values,[0.03,0.04,0.04])


    def test_observations_include_5_10_15_and_30_minute_returns(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(30):
            price=100+i
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":price,"high":price+0.5,
                         "low":price-0.5,"close":price,"volume":100})
        baseline=[x for x in build_observations(rows,"TEST") if x["pattern"]=="__baseline__"]
        self.assertTrue(baseline)
        for key in ("forward_1bar_return_pct","forward_2bar_return_pct",
                    "forward_3bar_return_pct","forward_6bar_return_pct"):
            self.assertIn(key,baseline[0])

    def test_horizon_research_separates_forward_windows_and_uses_paired_controls(self):
        obs=[]
        for day in range(1,11):
            date=f"2026-12-{day:02d}"
            base={"date":date,"timestamp":f"{date}T10:00:00+05:30","time_bucket":"01",
                  "pattern":"__baseline__"}
            control={"date":date,"timestamp":f"{date}T10:05:00+05:30","time_bucket":"01",
                     "pattern":"__baseline__"}
            event={**base,"pattern":"hammer"}
            for horizon in (1,2,3,6):
                key=f"forward_{horizon}bar_return_pct"
                base[key]=float(horizon)
                control[key]=0.0
                event[key]=float(horizon)
            obs.extend([base,control,event])
        rows=summarize_horizons(obs,"2026-12-08")
        self.assertEqual(len(rows),4)
        by_horizon={row["horizon_bars"]:row for row in rows}
        self.assertEqual(by_horizon[1]["test_paired_excess_mean_pct"],1.0)
        self.assertEqual(by_horizon[2]["test_paired_excess_mean_pct"],2.0)
        self.assertEqual(by_horizon[3]["test_paired_excess_mean_pct"],3.0)
        self.assertEqual(by_horizon[6]["test_paired_excess_mean_pct"],6.0)

    def test_fdr_uses_all_horizon_hypotheses_when_available(self):
        rows=[{"research":{"patterns":[{"pattern":"hammer","test_sign_p_value":0.001}],
                           "horizon_patterns":[
                               {"pattern":"hammer","horizon_bars":1,"test_sign_p_value":0.01},
                               {"pattern":"hammer","horizon_bars":2,"test_sign_p_value":0.04}]}}]
        apply_benjamini_hochberg(rows)
        values=[x["test_sign_fdr_q_value"] for x in rows[0]["research"]["horizon_patterns"]]
        self.assertEqual(values,[0.02,0.04])
        self.assertNotIn("test_sign_fdr_q_value",rows[0]["research"]["patterns"][0])


    def test_horizon_contexts_split_pattern_by_trend_regime(self):
        obs=[]
        for day in range(1,11):
            date=f"2026-12-{day:02d}"
            for trend,scale in (("trend_up",1.0),("trend_down",-1.0)):
                row={"date":date,"pattern":"hammer","pattern_trend_context":"hammer|"+trend}
                for horizon in (1,2,3,6):
                    row[f"forward_{horizon}bar_return_pct"]=scale*horizon
                obs.append(row)
        rows=summarize_horizon_contexts(obs,"2026-12-08")
        self.assertEqual(len(rows),8)
        up=[row for row in rows if row["pattern_trend_context"]=="hammer|trend_up"]
        down=[row for row in rows if row["pattern_trend_context"]=="hammer|trend_down"]
        self.assertEqual(len(up),4)
        self.assertEqual(len(down),4)
        self.assertEqual(up[-1]["test_mean_pct"],6.0)
        self.assertEqual(down[-1]["test_mean_pct"],-6.0)



    def test_cross_symbol_summary_aggregates_all_fdr_corrected_horizons(self):
        rows=[
            {"symbol":"AAA","research":{"horizon_patterns":[
                {"pattern":"bearish_marubozu","horizon_bars":1,"horizon_minutes":5,
                 "test_sign_p_value":0.01,"test_sign_fdr_q_value":0.02,
                 "test_paired_excess_mean_pct":0.10,"test_paired_excess_sessions_n":8,"test_n":40},
                {"pattern":"bearish_marubozu","horizon_bars":2,"horizon_minutes":10,
                 "test_sign_p_value":0.01,"test_sign_fdr_q_value":0.03,
                 "test_paired_excess_mean_pct":0.08,"test_paired_excess_sessions_n":8,"test_n":39},
                {"pattern":"doji","horizon_bars":3,"horizon_minutes":15,
                 "test_sign_p_value":0.50,"test_sign_fdr_q_value":0.50,
                 "test_paired_excess_mean_pct":0.01,"test_paired_excess_sessions_n":8,"test_n":30},
            ]}},
            {"symbol":"BBB","research":{"horizon_patterns":[
                {"pattern":"bearish_marubozu","horizon_bars":1,"horizon_minutes":5,
                 "test_sign_p_value":0.02,"test_sign_fdr_q_value":0.04,
                 "test_paired_excess_mean_pct":-0.04,"test_paired_excess_sessions_n":7,"test_n":35},
            ]}},
        ]
        summary=build_cross_symbol_summary(rows)
        self.assertEqual(summary["hypotheses_tested"],4)
        self.assertEqual(summary["significant_cohorts"],3)
        self.assertEqual(summary["by_horizon"]["5m"]["significant_cohorts"],2)
        pattern=summary["by_pattern"]["bearish_marubozu"]
        self.assertEqual(pattern["significant_cohorts"],3)
        self.assertEqual(pattern["symbols_with_repeat_significance"],1)
        self.assertEqual(pattern["repeat_sign_consistent_symbols"],1)
        self.assertEqual(summary["holdout_session_count_range"],[7,8])
        self.assertEqual(len(summary["strongest_examples"]),3)

    def test_end_to_end_summary_includes_horizons_and_trend_splits(self):
        obs=[]
        for day in range(1,11):
            date=f"2026-12-{day:02d}"
            base={"date":date,"timestamp":f"{date}T10:00:00+05:30","time_bucket":"01",
                  "pattern":"__baseline__","context":"trend_up|above_vwap|relvol_normal",
                  "candle_structure":"bullish_control_close","trend_context":"trend_up"}
            control={**base,"timestamp":f"{date}T10:05:00+05:30"}
            event={"date":date,"timestamp":base["timestamp"],"time_bucket":"01",
                   "pattern":"hammer","pattern_context":"hammer|trend_up|above_vwap|relvol_normal",
                   "pattern_trend_context":"hammer|trend_up","context":"trend_up|above_vwap|relvol_normal"}
            for horizon in (1,2,3,6):
                key=f"forward_{horizon}bar_return_pct"
                base[key]=float(horizon)
                control[key]=0.0
                event[key]=float(horizon)
            obs.extend([base,control,event])
        result=summarize(obs)
        self.assertEqual({row["horizon_bars"] for row in result["horizon_patterns"]},{1,2,3,6})
        self.assertEqual({row["horizon_bars"] for row in result["horizon_contexts"]},{1,2,3,6})
        self.assertEqual(result["horizon_patterns"][0]["test_paired_excess_sessions_n"],3)

    def test_volatility_context_labels_range_expansion_and_compression(self):
        from candle_research import volatility_context
        from datetime import datetime, timedelta
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        rows=[]
        for i in range(21):
            width=3.0 if i==20 else 1.0
            rows.append((start+timedelta(minutes=5*i),{
                "open":100.0,"high":100.0+width/2,"low":100.0-width/2,
                "close":100.0,"volume":100
            }))
        self.assertEqual(volatility_context(rows,20),"range_expansion")
        rows[20]=(rows[20][0],{"open":100.0,"high":100.2,"low":99.8,"close":100.0,"volume":100})
        self.assertEqual(volatility_context(rows,20),"range_compression")

    def test_false_breakout_research_uses_event_known_at_close_and_paired_controls(self):
        from candle_research import summarize_false_breakouts
        observations=[]
        for day in range(1,7):
            date=f"2026-12-{day:02d}"
            event_stamp=f"{date}T10:00:00+05:30"
            event={"date":date,"timestamp":event_stamp,"time_bucket":"01",
                   "pattern":"__baseline__","false_breakout_type":"failed_upside_breakout"}
            control={"date":date,"timestamp":f"{date}T10:05:00+05:30",
                     "time_bucket":"01","pattern":"__baseline__","false_breakout_type":None}
            for horizon in (1,2,3,6):
                key=f"forward_{horizon}bar_return_pct"
                event[key]=-float(horizon)
                control[key]=0.0
            observations.extend([event,control])
        result=summarize_false_breakouts(observations,"2026-12-04")
        self.assertEqual({row["horizon_bars"] for row in result},{1,2,3,6})
        row=next(x for x in result if x["horizon_bars"]==3)
        self.assertEqual(row["false_breakout_type"],"failed_upside_breakout")
        self.assertEqual(row["test_n"],3)
        self.assertEqual(row["test_paired_excess_mean_pct"],-3.0)
        self.assertIn("no future bars used to label",row["definition"])


    def test_false_breakout_direction_is_oriented_to_reversal_side(self):
        from candle_research import summarize_false_breakouts
        observations=[]
        for day in range(1,9):
            date=f"2026-12-{day:02d}"
            for kind,raw in (("failed_upside_breakout",-0.20),("failed_downside_breakout",0.20)):
                event={"date":date,"timestamp":f"{date}T10:00:00+05:30","time_bucket":"01",
                       "pattern":"__baseline__","false_breakout_type":kind}
                control={"date":date,"timestamp":f"{date}T10:05:00+05:30","time_bucket":"01",
                         "pattern":"__baseline__","false_breakout_type":None}
                for horizon in (1,2,3,6):
                    event[f"forward_{horizon}bar_return_pct"]=raw*horizon
                    control[f"forward_{horizon}bar_return_pct"]=0.0
                observations.extend([event,control])
        rows=summarize_false_breakouts(observations,"2026-12-06")
        row=next(x for x in rows if x["horizon_bars"]==3 and x["false_breakout_type"]=="failed_upside_breakout")
        self.assertEqual(row["directional_trade_side"],"SHORT")
        self.assertAlmostEqual(row["directional_test_mean_pct"],0.60)
        self.assertAlmostEqual(row["directional_test_paired_excess_mean_pct"],0.60)
        down=next(x for x in rows if x["horizon_bars"]==3 and x["false_breakout_type"]=="failed_downside_breakout")
        self.assertEqual(down["directional_trade_side"],"LONG")
        self.assertAlmostEqual(down["directional_test_mean_pct"],0.60)

    def test_false_breakout_volume_context_is_directional_and_stratified(self):
        from candle_research import summarize_false_breakout_volume_context
        observations=[]
        for day in range(1,9):
            date=f"2026-12-{day:02d}"
            for kind,band,ret in (("failed_upside_breakout","volume_high",-0.2),
                                  ("failed_downside_breakout","volume_low",0.1)):
                event={"date":date,"timestamp":f"{date}T10:00:00+05:30","time_bucket":"01",
                       "pattern":"__baseline__","false_breakout_type":kind,
                       "relative_volume_band":band}
                control={"date":date,"timestamp":f"{date}T10:05:00+05:30","time_bucket":"01",
                         "pattern":"__baseline__","false_breakout_type":None,
                         "relative_volume_band":band}
                for horizon in (1,2,3,6):
                    event[f"forward_{horizon}bar_return_pct"]=ret*horizon
                    control[f"forward_{horizon}bar_return_pct"]=0.0
                observations.extend([event,control])
        rows=summarize_false_breakout_volume_context(observations,"2026-12-06")
        self.assertEqual(len(rows),8)
        upside=next(x for x in rows if x["horizon_bars"]==3 and x["false_breakout_volume_group"]=="failed_upside_breakout|volume_high")
        self.assertAlmostEqual(upside["test_mean_pct"],0.6)
        self.assertAlmostEqual(upside["test_paired_excess_mean_pct"],0.6)


    def test_observation_relative_volume_uses_only_prior_completed_bars(self):
        from candle_research import build_observations
        from datetime import datetime, timedelta
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        rows=[]
        for i in range(30):
            volume=200 if i==20 else 100
            price=100.0+i*0.1
            rows.append({"timestamp":(start+timedelta(minutes=5*i)).isoformat(),
                         "open":price,"high":price+0.2,"low":price-0.2,
                         "close":price,"volume":volume})
        observations=build_observations(rows,"TEST")
        event=next(x for x in observations if x["timestamp"]==(start+timedelta(minutes=5*20)).isoformat() and x["pattern"]=="__baseline__")
        self.assertEqual(event["relative_volume_ratio"],2.0)
        self.assertEqual(event["relative_volume_band"],"volume_high")


    def test_opening_range_breakout_labels_only_first_attempt_per_side(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(32):
            price=100.0
            high,low,close=100.5,99.5,100.0
            if i<3:
                high,low=101.0,99.0
            if i==20:
                high,low,close=102.0,100.0,100.8
            if i==21:
                high,low,close=103.0,100.0,100.9
            if i==22:
                high,low,close=100.0,98.0,99.2
            if i==23:
                high,low,close=100.0,97.5,99.1
            rows.append({"timestamp":(start+timedelta(minutes=5*i)).isoformat(),
                         "open":price,"high":high,"low":low,"close":close,"volume":100})
        obs=build_observations(rows,"TEST")
        baseline=[x for x in obs if x["pattern"]=="__baseline__"]
        events=[x for x in baseline if x.get("opening_range_event_type")]
        self.assertEqual([(x["timestamp"],x["opening_range_event_type"]) for x in events],[
            ((start+timedelta(minutes=5*20)).isoformat(),"failed_upside_breakout"),
            ((start+timedelta(minutes=5*22)).isoformat(),"failed_downside_breakout")
        ])

    def test_opening_range_confirmed_breakout_direction_is_continuation(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(32):
            high,low,close=100.5,99.5,100.0
            if i<3:
                high,low=101.0,99.0
            if i==20:
                high,low,close=102.0,100.0,101.5
            rows.append({"timestamp":(start+timedelta(minutes=5*i)).isoformat(),
                         "open":100.0,"high":high,"low":low,"close":close,"volume":100})
        obs=build_observations(rows,"TEST")
        event=next(x for x in obs if x["pattern"]=="__baseline__" and x.get("opening_range_event_type"))
        self.assertEqual(event["opening_range_event_type"],"confirmed_upside_breakout")
        self.assertIsNone(event["false_breakout_type"])

    def test_opening_range_breakout_directional_summary_compares_all_four_types(self):
        from candle_research import summarize_opening_range_breakouts
        observations=[]
        cases=(("failed_upside_breakout",-0.2),("failed_downside_breakout",0.2),
               ("confirmed_upside_breakout",0.2),("confirmed_downside_breakout",-0.2))
        for day in range(1,9):
            date=f"2026-12-{day:02d}"
            for kind,raw in cases:
                event={"date":date,"timestamp":f"{date}T10:00:00+05:30","time_bucket":"01",
                       "pattern":"__baseline__","opening_range_event_type":kind}
                control={"date":date,"timestamp":f"{date}T10:05:00+05:30","time_bucket":"01",
                         "pattern":"__baseline__","opening_range_event_type":None}
                for horizon in (1,2,3,6):
                    event[f"forward_{horizon}bar_return_pct"]=raw*horizon
                    control[f"forward_{horizon}bar_return_pct"]=0.0
                observations.extend([event,control])
        rows=summarize_opening_range_breakouts(observations,"2026-12-06")
        self.assertEqual(len([x for x in rows if x["horizon_bars"]==3]),4)
        for row in [x for x in rows if x["horizon_bars"]==3]:
            self.assertAlmostEqual(row["test_mean_pct"],0.6)
            self.assertAlmostEqual(row["test_paired_excess_mean_pct"],0.6)


    def test_early_opening_range_event_is_kept_but_volume_is_marked_insufficient(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        for i in range(12):
            high,low,close=100.5,99.5,100.0
            if i<3:
                high,low=101.0,99.0
            if i==3:
                high,low,close=102.0,100.0,100.8
            rows.append({"timestamp":(start+timedelta(minutes=5*i)).isoformat(),
                         "open":100.0,"high":high,"low":low,"close":close,"volume":100})
        obs=build_observations(rows,"TEST")
        event=next(x for x in obs if x["pattern"]=="__baseline__" and x.get("opening_range_event_type"))
        self.assertEqual(event["timestamp"],(start+timedelta(minutes=15)).isoformat())
        self.assertEqual(event["opening_range_event_type"],"failed_upside_breakout")
        self.assertEqual(event["relative_volume_band"],"volume_insufficient")

if __name__=="__main__": unittest.main()
