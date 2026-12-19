import unittest
from candle_research import classify_candle, classify_candle_structure, build_observations, summarize, market_context, sign_test_p_value, apply_benjamini_hochberg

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
        for i in range(25):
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
        for i in range(25):
            stamp=start+timedelta(minutes=5*i)
            price=100+(i%3)*0.01
            rows.append({"timestamp":stamp.isoformat(),"open":price,"high":price+0.5,
                         "low":price-0.5,"close":price+0.01,"volume":100})
        obs=build_observations(rows,"TEST")
        baseline=[x for x in obs if x["pattern"]=="__baseline__"]
        self.assertEqual(len(baseline),2)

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
        for i in range(25):
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":100,"high":101,"low":99,"close":100.01,"volume":100})
        del rows[10]
        obs=build_observations(rows,"TEST")
        self.assertFalse([x for x in obs if x["pattern"]=="__baseline__"])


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
        for i in range(25):
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":100,"high":101,"low":99,"close":100.01,"volume":100})
        rows[10]["close"]=float("nan")
        obs=build_observations(rows,"TEST")
        self.assertFalse([x for x in obs if x["pattern"]=="__baseline__"])

    def test_historical_research_rejects_timezone_naive_timestamps(self):
        from datetime import datetime, timedelta
        rows=[]
        start=datetime(2026,12,1,9,15)
        for i in range(25):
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

if __name__=="__main__": unittest.main()
