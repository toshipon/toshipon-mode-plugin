"""A dry run says whether the adapters a real run needs are configured, and a real run that
would stop on a missing one changes nothing."""

from support import HarnessError, LoopCase, pipeline, st


class MissingAdapter(LoopCase):
    def test_a_dry_run_names_the_adapter_a_real_run_would_stop_on(self):
        plan = pipeline.plan(self.home, self.config, self.settings, self.tick())
        self.assertEqual(plan["estimated_llm_calls"], 5)
        self.assertEqual(plan["agents"], {"analyst": "not_configured", "auditor": "not_configured"})
        self.assertFalse(plan["ready"])
        self.assertEqual(len(plan["blocked"]), 2)
        self.assertIn("agents.analyst", plan["blocked"][0])
        self.assertIn("step prompt", plan["blocked"][0])

    def test_a_dry_run_with_both_adapters_is_ready(self):
        stub = {"argv": ["true"], "dry_run_safe": True}
        self.configure(sources=self.settings["sources"], agents={"analyst": stub, "auditor": stub})
        plan = pipeline.plan(self.home, self.config, self.settings, self.tick())
        self.assertEqual(plan["agents"], {"analyst": "configured", "auditor": "configured"})
        self.assertTrue(plan["ready"])
        self.assertEqual(plan["blocked"], [])

    def test_a_dry_run_that_needs_no_call_is_ready_without_adapters(self):
        self.configure(sources=[])
        plan = pipeline.plan(self.home, self.config, self.settings, self.tick())
        self.assertEqual(plan["estimated_llm_calls"], 0)
        self.assertTrue(plan["ready"])

    def test_a_real_run_stops_before_it_ingests_or_opens_a_cycle(self):
        with self.assertRaises(HarnessError) as stopped:
            pipeline.run_daily(self.home, self.config, self.settings, self.tick())
        self.assertIn("agents.analyst", str(stopped.exception))
        self.assertFalse(st.ledger_path(self.home).exists())  # nothing ingested, no cycle
