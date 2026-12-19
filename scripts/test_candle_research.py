import unittest
from candle_research import classify_candle, build_observations, summarize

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
        for i in range(12):
            stamp=start+timedelta(minutes=5*i)
            rows.append({"timestamp":stamp.isoformat(),"open":100,"high":101,"low":99,"close":100.01,"volume":100})
        obs=build_observations(rows,"TEST")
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

if __name__=="__main__": unittest.main()
