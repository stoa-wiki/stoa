import os

import aws_cdk as cdk

from stoa_infra.lite_stack import StoaLiteStack
from stoa_infra.stoa_stack import DEFAULT_REGION, StoaStack

app = cdk.App()
_env = cdk.Environment(
    account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
    region=os.environ.get("CDK_DEFAULT_REGION", DEFAULT_REGION),
)

# --- Self-host TIER selection ----------------------------------------------------------------
# `-c tier=lite|production` picks WHICH cloud shape gets synthesized. `production` (the default) is
# the Fargate + ALB + NAT + Aurora StoaStack. `lite` is the cheap single-box StoaLiteStack
# (EC2 + RDS + EIP + Caddy + S3, no ALB/NAT). Both are their OWN stacks; the tier switch is purely
# additive, so choosing one never perturbs the other.
tier = (app.node.try_get_context("tier") or "production").lower()

if tier == "lite":
    # The lite box is single-user by its network shape (public box reached over HTTPS, managed via
    # SSM), so — unlike the ALB stack — it needs no auth/allowedIp guard to synth.
    StoaLiteStack(app, "StoaLiteStack", env=_env)
else:
    # StoaStack's constructor FAILS LOUD without an access-mode context (`-c auth=true` or
    # `-c allowedIp`) — a deliberate guard so it never deploys an open ALB. Because CDK constructs
    # every stack in the app to synth/deploy any one of them, only construct StoaStack when its
    # context is present, so `cdk synth`/the lite tier work independently. Every real StoaStack
    # deploy path (deploy.sh) always passes that context, so this changes nothing for StoaStack.
    if app.node.try_get_context("auth") or app.node.try_get_context("allowedIp"):
        StoaStack(app, "StoaStack", env=_env)

app.synth()
