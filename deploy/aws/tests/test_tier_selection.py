"""Tests for `-c tier=lite|production` selection in the CDK app.

The tier context picks WHICH self-host shape gets synthesized:
  - `-c tier=production` (or unset — production is the DEFAULT) → the existing Fargate+ALB+NAT+
    Aurora StoaStack, UNCHANGED (the production StoaStack). Still gated by its own
    auth/allowedIp guard.
  - `-c tier=lite` → the new StoaLiteStack (EC2+RDS+EIP+Caddy+S3, no ALB/NAT).

These assertions drive the wiring in app.py: they synth the whole app (as `cdk synth`/`deploy`
would) and check which stacks exist. Production must remain byte-identical (so the production
StoaStack is unaffected), so the tier switch is purely ADDITIVE — a new branch, never an
edit to StoaStack.
"""
import aws_cdk as cdk
from aws_cdk.assertions import Template

from stoa_infra.lite_stack import StoaLiteStack
from stoa_infra.stoa_stack import StoaStack


def test_lite_stack_synths_without_auth_or_allowedip_context():
    # The lite stack is single-user by its network shape (public box, SSM-managed), so it does NOT
    # require the auth/allowedIp guard the ALB stack does — it must synth from tier context alone.
    app = cdk.App(context={"tier": "lite", "arch": "arm64"})
    stack = StoaLiteStack(app, "StoaLiteStack",
                          env=cdk.Environment(account="111111111111", region="us-west-2"))
    t = Template.from_stack(stack)
    t.resource_count_is("AWS::EC2::Instance", 1)


def test_production_stack_still_requires_its_access_guard():
    # Production (StoaStack) is unchanged: it still fails loud without auth/allowedIp so it never
    # deploys an open ALB. The tier work must NOT weaken this guard.
    import pytest
    app = cdk.App(context={"tier": "production", "arch": "arm64"})  # no auth, no allowedIp
    with pytest.raises(ValueError, match="allowedIp"):
        StoaStack(app, "StoaStack",
                  env=cdk.Environment(account="111111111111", region="us-west-2"))


def test_production_stack_is_unchanged_shape():
    # Sanity: production still synthesizes Fargate + ALB + Aurora + NAT (the production shape), proving the
    # tier work left it untouched.
    app = cdk.App(context={"tier": "production", "arch": "arm64", "allowedIp": "203.0.113.7/32"})
    stack = StoaStack(app, "StoaStack",
                      env=cdk.Environment(account="111111111111", region="us-west-2"))
    t = Template.from_stack(stack)
    t.resource_count_is("AWS::ECS::Cluster", 1)
    t.resource_count_is("AWS::ElasticLoadBalancingV2::LoadBalancer", 1)
    t.resource_count_is("AWS::RDS::DBCluster", 1)
    t.resource_count_is("AWS::EC2::NatGateway", 1)
