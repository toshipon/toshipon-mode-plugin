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

    def test_a_real_run_opens_no_cycle_it_could_not_take_a_step_in(self):
        with self.assertRaises(HarnessError) as stopped:
            pipeline.run_daily(self.home, self.config, self.settings, self.tick())
        self.assertIn("agents.analyst", str(stopped.exception))
        state = self.state()
        self.assertIsNone(state["open_cycle"])  # the evidence is kept, no cycle was opened
        self.assertEqual(pipeline.next_action(state)["action"], "start_cycle")

    def test_an_open_cycle_waiting_for_a_missing_adapter_stops_before_anything_is_read(self):
        self.ingest_synthetic()
        pipeline.step_prompt(self.home, self.config, self.settings, "observe", self.tick())
        before = st.ledger_path(self.home).read_bytes()
        with self.assertRaises(HarnessError):
            pipeline.run_daily(self.home, self.config, self.settings, self.tick())
        self.assertEqual(st.ledger_path(self.home).read_bytes(), before)

    def test_an_analyst_alone_still_runs_up_to_the_audit(self):
        """The audit may be recorded by hand: what the analyst did before it is kept."""
        from support import Backend

        backend = Backend()
        self.configure(sources=self.settings["sources"], agents={"analyst": {"argv": ["true"]}})
        plan = pipeline.plan(self.home, self.config, self.settings, self.tick())
        self.assertFalse(plan["ready"])
        self.assertIn("agents.auditor", plan["blocked"][0])
        real = pipeline.agent_invoker

        def scripted(home, config, settings, budget=None):
            check = real(home, config, settings, budget)

            def call(stage, body, classification):
                if pipeline.STAGE_ROLES[stage][2] not in settings["agents"]:
                    return check(stage, body, classification)  # raises: not configured
                return backend(stage, body, classification)

            return call

        pipeline.agent_invoker = scripted
        self.addCleanup(setattr, pipeline, "agent_invoker", real)
        with self.assertRaises(HarnessError) as stopped:
            pipeline.run_daily(self.home, self.config, self.settings, self.tick())
        self.assertIn("agents.auditor", str(stopped.exception))
        self.assertEqual(backend.stages(), ["observe", "structure", "hypothesize"])
        self.assertEqual(pipeline.next_action(self.state())["stage"], "audit")

    def test_the_dry_run_counts_the_cycle_a_run_opens_after_this_one(self):
        """One stage is left and the limit leaves room: the next cycle's stages count too."""
        self.configure(sources=self.settings["sources"], agents={"analyst": {"argv": ["true"]}})
        from support import Backend

        self.run_daily(Backend(), budget=None)
        state = self.state()
        self.assertEqual(pipeline.next_action(state)["action"], "none")
        plan = pipeline.plan(self.home, self.config, self.settings, self.tick())
        self.assertTrue(plan["ready"])  # nothing to call
        self.assertEqual(plan["agents"]["auditor"], "not_configured")
