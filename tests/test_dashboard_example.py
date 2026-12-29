"""Validate example entity contracts and safe local dashboard rendering."""

import ast
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("render_dashboard", ROOT / "tools/render_dashboard.py")
RENDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RENDER)


class DashboardExampleTests(unittest.TestCase):
    def setUp(self):
        self.mapping = json.loads((ROOT / "examples/evse-entity-map.json").read_text())
        self.actual = {key: key.replace(".evse_", ".test_charger_") for key in self.mapping}

    def test_example_uses_existing_entity_keys_and_only_builtin_cards(self):
        dashboard = json.loads((ROOT / "examples/evse-dashboard.yaml").read_text())
        self.assertEqual(len(dashboard["views"]), 4)
        self.assertEqual(set(self.mapping), set(RENDER.ENTITY.findall(json.dumps(dashboard))))
        tree = ast.parse((ROOT / "custom_components/ocular_evse/sensor.py").read_text())
        sensor_keys = {kw.value.value for node in ast.walk(tree) if isinstance(node, ast.Call)
                       and isinstance(node.func, ast.Name) and node.func.id == "OcularSensorDescription"
                       for kw in node.keywords if kw.arg == "key" and isinstance(kw.value, ast.Constant)}
        allowed = {"sensor": sensor_keys | {"charging_source"},
                   "binary_sensor": {"plug_connected", "bluetooth_connected", "problem", "charging_expected", "charging_problem"},
                   "switch": {"charging", "repeated_schedule", *(f"schedule_day_{i}" for i in range(7))},
                   "time": {"schedule_start", "schedule_stop", *(f"schedule_day_{i}_{kind}" for i in range(7) for kind in ("start", "stop"))},
                   "number": {"start_current", "once_delay_minutes", "once_duration_minutes", "once_energy_kwh"},
                   "button": {"apply_schedule", "discard_schedule", "refresh_schedule", "start_once_off", "synchronize_time"},
                   "event": {"charging_session"}}
        for placeholder in self.mapping:
            domain, key = placeholder.split(".evse_")
            self.assertIn(key, allowed[domain])
        def walk(value):
            if isinstance(value, dict):
                if "type" in value:
                    self.assertNotIn("custom:", value["type"])
                if value.get("type") == "statistics-graph":
                    self.assertEqual(value["entities"], ["sensor.evse_total_energy"])
                    self.assertEqual(value["stat_types"], ["change"])
                    self.assertEqual(value["chart_type"], "bar")
                for child in value.values(): walk(child)
            elif isinstance(value, list):
                for child in value: walk(child)
        walk(dashboard)

    def test_renderer_replaces_action_and_template_references(self):
        dashboard = RENDER.render_dashboard(self.actual)
        rendered = json.dumps(dashboard)
        self.assertFalse(RENDER.ENTITY.findall(rendered))
        for entity in self.actual.values():
            self.assertIn(entity, rendered)
        self.assertIn("sensor.test_charger_last_charging_record", rendered)
        self.assertIn("switch.test_charger_charging", rendered)

    def test_missing_empty_wrong_domain_and_nonobject_maps_are_rejected(self):
        invalid_maps = [[], {}, self.mapping, dict(self.actual, **{"sensor.evse_power": "switch.wrong_domain"})]
        for mapping in invalid_maps:
            with self.subTest(mapping_type=type(mapping).__name__):
                with self.assertRaises(ValueError):
                    RENDER.render_dashboard(mapping)

    def test_real_entity_ids_may_legitimately_match_example_names(self):
        identity = {key: key for key in self.mapping}
        self.assertEqual(RENDER.render_dashboard(identity)["title"], "BESEN / Ocular EVSE")

    def test_companion_example_renders_all_views_and_confirms_actions(self):
        mapping = json.loads((ROOT / "examples/companion-entity-map.json").read_text())
        actual = {k: k.replace(".evse_", ".demo_") for k in mapping}
        views = RENDER.render_dashboard(actual, companion=True)["views"]
        self.assertEqual([v["title"] for v in views],
                         ["Charging", "Energy", "Solar", "Schedules", "Diagnostics"])
        self.assertFalse(RENDER.ENTITY.findall(json.dumps(views)))
        self.assertNotIn("custom:", json.dumps(views))
        commands = [c for c in views[0]["cards"] if c.get("card", {}).get("type") == "button"]
        self.assertEqual(len(commands), 2)
        for command in commands:
            conditions = {c["entity"]: c["state"] for c in command["conditions"]}
            self.assertEqual(conditions["sensor.demo_charger_mode"], "online")
            self.assertEqual(conditions["sensor.demo_ocpp_reports"], "recent")
            self.assertIn("confirmation", command["card"]["tap_action"])
        draft = views[3]["cards"][1]
        self.assertEqual(draft["conditions"][0]["entity"], "sensor.demo_schedule_draft")
        for card in draft["card"]["cards"]:
            self.assertIn("confirmation", card["tap_action"])
        charts = [c for c in views[1]["cards"] if c["type"] == "statistics-graph"]
        self.assertEqual([c["period"] for c in charts], ["hour", "day", "month"])
        for chart in charts:
            self.assertEqual(chart["stat_types"], ["change"])
            self.assertEqual(chart["entities"], ["sensor.demo_companion_energy"])
        labels = json.loads((ROOT / "custom_components/ocular_evse/strings.json").read_text())["entity"]
        for placeholder in mapping:
            domain, key = placeholder.split(".evse_")
            if not key.startswith("ocpp_"):
                self.assertIn(key, labels[domain])

    def test_reminders_only_notify_and_distinguish_unavailable(self):
        with self.assertRaises(ValueError):
            RENDER.render_reminders({})
        for name in ("evse", "companion"):
            mapping = json.loads((ROOT / f"examples/{name}-entity-map.json").read_text())
            rules = RENDER.render_reminders({k: k.replace(".evse_", ".demo_") for k in mapping})
            self.assertEqual([r["triggers"][0]["at"] for r in rules], ["20:30:00", "00:05:00"])
            for rule in rules:
                choices = rule["actions"][0]["choose"]
                self.assertEqual(choices[1]["conditions"][0]["state"], ["unknown", "unavailable"])
                for branch in choices:
                    self.assertTrue(branch["conditions"][0]["entity_id"].startswith("binary_sensor.demo_"))
                    self.assertEqual([a["action"] for a in branch["sequence"]],
                                     ["persistent_notification.create"])

    def test_cli_writes_only_new_file_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            mapping = folder / "map.json"
            output = folder / "dashboard.yaml"
            mapping.write_text(json.dumps(self.actual))
            command = [sys.executable, "-B", str(ROOT / "tools/render_dashboard.py"),
                       "--map", str(mapping), "--output", str(output)]
            first = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            original = output.read_bytes()
            second = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(json.loads(original)["title"], "BESEN / Ocular EVSE")
