import sys

from faults import reset, scenarios
from pipelines import orders_etl


def run_scenario(scenario_id):
    if scenario_id not in scenarios.ALL_SCENARIOS:
        raise SystemExit(f"Unknown scenario: {scenario_id}")

    scenario = scenarios.ALL_SCENARIOS[scenario_id]

    reset.reset()

    if scenario["fault"] is not None:
        scenario["fault"]()
        print(f"Injected fault for {scenario_id}")
    else:
        print(f"{scenario_id} is a control scenario, no fault injected")

    print(f"Incident: {scenario['incident']}")
    print("-" * 60)

    if not scenario.get("run_pipeline", True):
        print("Pipeline did not run for this scenario.")
        return {"status": "not_run"}

    return orders_etl.run()


if __name__ == "__main__":
    run_scenario(sys.argv[1] if len(sys.argv) > 1 else "SC01")