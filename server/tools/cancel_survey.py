"""Preview a portal survey. Only write with an explicit configuration and mode."""
import argparse

from server.relay import CANCEL_REASONS, stripe_api, stripe_get


def configure(mode, apply_to=None):
    configs = stripe_get("billing_portal/configurations", {"is_default": "true"}).get("data", [])
    if len(configs) != 1 or not configs[0].get("active") or configs[0].get("livemode") != (mode == "live"):
        raise SystemExit("Check the Stripe account, default configuration and mode.")
    portal = configs[0]
    cancel = portal["features"]["subscription_cancel"]
    if not cancel["enabled"] or cancel["mode"] != "at_period_end":
        raise SystemExit("Check end-of-period cancellation in the Stripe dashboard.")
    current = cancel.get("cancellation_reason") or {}
    print(mode, portal["id"], "Current survey:", current, "Proposed:", CANCEL_REASONS)
    if not apply_to:
        return
    if apply_to != portal["id"]:
        raise SystemExit("Configuration changed. Preview again.")
    prefix = "features[subscription_cancel][cancellation_reason]"
    form = {prefix + "[enabled]": "true"}
    for i, reason in enumerate(CANCEL_REASONS):
        form[f"{prefix}[options][{i}]"] = reason
    updated = stripe_api("billing_portal/configurations/" + apply_to, form)
    survey = updated["features"]["subscription_cancel"]["cancellation_reason"]
    if not survey["enabled"] or set(survey["options"]) != set(CANCEL_REASONS):
        raise SystemExit("Survey verification failed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("test", "live"))
    parser.add_argument("--apply-to", help="Default configuration ID printed by the preview")
    args = parser.parse_args()
    configure(args.mode, args.apply_to)
