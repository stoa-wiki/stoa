"""Tests for the AWS-lite tier (`-c tier=lite`) — a cheap single-box shape.

The lite tier is a genuinely DIFFERENT shape from production (StoaStack), not a downscaled
Fargate stack: ONE EC2 `t4g.small` in a PUBLIC subnet with an Elastic IP running the same
container image via Docker + Caddy (auto Let's-Encrypt HTTPS), a managed RDS `db.t4g.micro`
(Postgres 16 + pgvector) in isolated subnets, the brain bundle in a versioned S3 bucket —
**NO ALB, NO NAT**. The public-subnet box egresses to Bedrock/ECR/Let's-Encrypt through the free
Internet Gateway, which is the ~$48/mo of vanished flat infra that makes lite ~$25-30/mo.

These assertions pin the lite CONTRACT (the resources synth produces + their security posture),
mirroring test_stoa_stack.py's role for production. They must be able to synth WITHOUT a real
Docker build (CDK stubs the DockerImageAsset at synth), so they run in CI like the prod tests.
"""
import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from stoa_infra.lite_stack import StoaLiteStack


def _lite_template(context: dict | None = None) -> Template:
    ctx = {"tier": "lite", "arch": "arm64"}
    if context:
        ctx.update(context)
    app = cdk.App(context=ctx)
    stack = StoaLiteStack(app, "TestStoaLiteStack",
                          env=cdk.Environment(account="111111111111", region="us-west-2"))
    return Template.from_stack(stack)


# --- The lite shape: EC2 + RDS + EIP + S3, and crucially NO ALB / NO NAT ---------------------

def test_lite_has_exactly_one_ec2_instance():
    # ONE box runs everything (FastAPI + in-process job runner + Caddy) — single-user, single-box.
    _lite_template().resource_count_is("AWS::EC2::Instance", 1)


def test_lite_ec2_is_t4g_small_graviton():
    # t4g.small (2 GB, ARM/Graviton, burstable) is the cost-optimal size: inference is OFF-box
    # (remote Bedrock/BYO) and Postgres is on RDS, so the box only carries the ~1 GB app + ~1 GB
    # headroom. (The identical image runs prod in a 1 GB Fargate task.)
    _lite_template().has_resource_properties("AWS::EC2::Instance", Match.object_like({
        "InstanceType": "t4g.small",
    }))


def test_lite_has_no_load_balancer():
    # The defining difference from production: no ALB. Caddy on the box terminates TLS.
    _lite_template().resource_count_is("AWS::ElasticLoadBalancingV2::LoadBalancer", 0)


def test_lite_has_no_nat_gateway():
    # No NAT — the box sits in a PUBLIC subnet and egresses to Bedrock/ECR via the free IGW.
    # This is the ~$32/mo of vanished flat infra that makes lite a different shape.
    _lite_template().resource_count_is("AWS::EC2::NatGateway", 0)


def test_lite_has_no_cloudfront():
    # No CloudFront either (that's the production auth-mode HTTPS path). Caddy does HTTPS here.
    _lite_template().resource_count_is("AWS::CloudFront::Distribution", 0)


def test_lite_allocates_an_elastic_ip_associated_to_the_instance():
    # Elastic IP survives an instance rebuild, so the DNS A-record (and Caddy cert) never break.
    t = _lite_template()
    t.resource_count_is("AWS::EC2::EIP", 1)
    t.resource_count_is("AWS::EC2::EIPAssociation", 1)


# --- RDS: managed db.t4g.micro, Postgres 16, single-AZ, isolated, encrypted -------------------

def test_lite_provisions_managed_rds_postgres_not_aurora():
    # Managed RDS instance (no Postgres ops for the user) — a single DBInstance, NOT an Aurora
    # cluster (Aurora is the production tier). pgvector rides on RDS Postgres 16.
    t = _lite_template()
    t.resource_count_is("AWS::RDS::DBInstance", 1)
    t.resource_count_is("AWS::RDS::DBCluster", 0)
    t.has_resource_properties("AWS::RDS::DBInstance", Match.object_like({
        "Engine": "postgres",
        "DBInstanceClass": "db.t4g.micro",
    }))


def test_lite_rds_is_single_az_encrypted_and_not_public():
    t = _lite_template()
    t.has_resource_properties("AWS::RDS::DBInstance", Match.object_like({
        "MultiAZ": False,                 # single-AZ: lite is not HA (that's production)
        "StorageEncrypted": True,         # at-rest encryption (free, AWS-managed key)
        "PubliclyAccessible": False,      # reachable only from the box's SG, never the internet
    }))


# PG minors RDS no longer lets you CREATE in us-west-2 (end-of-standard-support / create-blocked;
# verified via `aws rds describe-db-engine-versions --engine postgres`: 16.9 is the earliest still
# creatable). A fresh `cdk deploy` on any of these would fail to create — keep the pin clear of them.
_CREATE_BLOCKED_PG_MINORS = {"16.1", "16.2", "16.3", "16.4", "16.5", "16.6", "16.7", "16.8"}


def test_lite_rds_engine_version_is_supported_postgres_16():
    # Pin a supported PG16 minor (mirrors the prod Aurora version-pinning discipline).
    t = _lite_template()
    instances = t.find_resources("AWS::RDS::DBInstance")
    versions = [i["Properties"]["EngineVersion"] for i in instances.values()]
    assert versions, "expected an RDS DBInstance with a pinned EngineVersion"
    for v in versions:
        assert str(v).startswith("16."), f"expected a Postgres 16.x minor, got {v}"
        assert v not in _CREATE_BLOCKED_PG_MINORS, (
            f"Postgres {v} is create-blocked on RDS — bump the pinned minor")


# --- S3: deterministic name so a box rebuild reattaches the bundle; versioned -----------------

def test_lite_s3_bucket_name_is_deterministic():
    # Deterministic naming (stoa-lite-{account}-{region}) so a rebuilt box reattaches the SAME
    # bundle — no random suffix to rediscover. Distinct from the prod bucket (never collides).
    _lite_template().has_resource_properties("AWS::S3::Bucket", Match.object_like({
        "BucketName": "stoa-lite-111111111111-us-west-2",
    }))


def test_lite_s3_bucket_is_versioned_and_blocks_public_access():
    t = _lite_template()
    t.has_resource_properties("AWS::S3::Bucket", Match.object_like({
        "VersioningConfiguration": {"Status": "Enabled"},
        "PublicAccessBlockConfiguration": Match.object_like({
            "BlockPublicAcls": True, "RestrictPublicBuckets": True,
        }),
    }))


# --- IAM: the box's instance role is least-privilege (mirrors the prod task role) -------------

def test_lite_instance_role_bedrock_is_invoke_only_all_models():
    # Same product decision as prod: INVOKE-ONLY across all foundation-models + inference-profiles
    # (the Bedrock console model-access is the real boundary), never bedrock:* / manage / train.
    t = _lite_template()
    policies = t.find_resources("AWS::IAM::Policy")
    invoke_only = {"bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"}
    bedrock_stmts = []
    for logical_id, policy in policies.items():
        for stmt in policy["Properties"]["PolicyDocument"]["Statement"]:
            actions = stmt.get("Action", [])
            if isinstance(actions, str):
                actions = [actions]
            if any(str(a).startswith("bedrock:") for a in actions):
                bedrock_stmts.append((logical_id, actions))
    assert bedrock_stmts, "expected a Bedrock invoke policy on the instance role"
    for logical_id, actions in bedrock_stmts:
        assert set(actions) == invoke_only, (
            f"Bedrock policy {logical_id} must be invoke-only, got {actions}")


def test_lite_instance_role_s3_is_least_privilege():
    # Only the ops the storage provider uses (get/put/delete on the object ARN) — no List*, no
    # object-lock, no s3:* (same least-privilege posture as the prod task role).
    t = _lite_template()
    policies = t.find_resources("AWS::IAM::Policy")
    found = False
    for logical_id, policy in policies.items():
        for stmt in policy["Properties"]["PolicyDocument"]["Statement"]:
            actions = stmt.get("Action", [])
            if isinstance(actions, str):
                actions = [actions]
            if any(str(a).startswith("s3:Get") for a in actions):
                assert set(actions) == {"s3:GetObject", "s3:PutObject", "s3:DeleteObject"}, (
                    f"S3 policy {logical_id} must be get/put/delete only, got {actions}")
                found = True
            for banned in ("s3:*", "s3:PutObjectLegalHold", "s3:PutObjectRetention"):
                assert banned not in actions, f"{banned} must not be granted ({logical_id})"
    assert found, "expected a least-privilege S3 policy on the instance role"


def test_lite_instance_role_has_ssm_core_for_keyless_management():
    # SSM Session Manager (no SSH port, no key pair) is how the operator reaches the box.
    t = _lite_template()
    t.has_resource_properties("AWS::IAM::Role", Match.object_like({
        "ManagedPolicyArns": Match.array_with([
            Match.object_like({
                "Fn::Join": Match.array_with([
                    Match.array_with([Match.string_like_regexp(".*AmazonSSMManagedInstanceCore.*")]),
                ]),
            }),
        ]),
    }))


# --- Security group: ONLY 80 + 443 open to the world (Caddy + Let's-Encrypt); no SSH ----------

def test_lite_sg_opens_only_80_and_443_to_the_world():
    # A public HTTPS box (the VPS model): 80 (Let's-Encrypt HTTP-01 + redirect) and 443 (the app)
    # from 0.0.0.0/0. NOTHING else public — no 22 (SSH), no 8000, no 5432.
    t = _lite_template()
    sgs = t.find_resources("AWS::EC2::SecurityGroup")
    world_ports = set()
    for props in (v["Properties"] for v in sgs.values()):
        for rule in props.get("SecurityGroupIngress", []):
            if rule.get("CidrIp") == "0.0.0.0/0":
                world_ports.add(rule.get("FromPort"))
    assert world_ports == {80, 443}, (
        f"lite must open ONLY 80+443 to the world, got {sorted(world_ports)}")


def test_lite_no_ssh_port_22_anywhere():
    # SSM replaces SSH — port 22 must never be open (a scanned/brute-forced surface we don't need).
    t = _lite_template()
    sgs = t.find_resources("AWS::EC2::SecurityGroup")
    for props in (v["Properties"] for v in sgs.values()):
        for rule in props.get("SecurityGroupIngress", []):
            assert rule.get("FromPort") != 22, "port 22 (SSH) must not be open — use SSM"


def test_lite_sg_descriptions_are_aws_valid():
    # REAL-DEPLOY BUG GUARD (2026-07-15): AWS rejects a security-group rule description containing
    # any char outside `a-zA-Z0-9. _-:/()#,@[]+=&;{}!$*` — notably NO apostrophe. The first lite
    # deploy CREATE_FAILED on "HTTP (Let's-Encrypt …)" (the apostrophe in "Let's"). This is the same
    # class as the production "non-ASCII SG description" bug: invisible to unit tests + cfn-lint, only
    # surfaces on a real deploy. Assert every SG rule description in the synthesized template — both
    # inline SecurityGroupIngress entries and standalone SecurityGroupIngress resources — is valid.
    import re
    allowed = re.compile(r"^[A-Za-z0-9. _\-:/()#,@\[\]+=&;{}!$*]*$")
    t = _lite_template()

    def _check(desc: str, where: str) -> None:
        assert isinstance(desc, str) and allowed.match(desc), (
            f"invalid SG-rule description at {where}: {desc!r} — AWS allows only "
            r"a-zA-Z0-9. _-:/()#,@[]+=&;{}!$* (no apostrophe)")

    for logical_id, sg in t.find_resources("AWS::EC2::SecurityGroup").items():
        for rule in sg["Properties"].get("SecurityGroupIngress", []):
            if "Description" in rule:
                _check(rule["Description"], f"{logical_id} inline ingress")
        for rule in sg["Properties"].get("SecurityGroupEgress", []):
            if "Description" in rule:
                _check(rule["Description"], f"{logical_id} inline egress")
    for logical_id, rule in t.find_resources("AWS::EC2::SecurityGroupIngress").items():
        if "Description" in rule["Properties"]:
            _check(rule["Properties"]["Description"], f"{logical_id}")


def test_lite_db_ingress_is_from_the_box_sg_only():
    # RDS admits Postgres (5432) ONLY from the box's security group — never the internet.
    t = _lite_template()
    t.has_resource_properties("AWS::EC2::SecurityGroupIngress", Match.object_like({
        "FromPort": 5432,
        "SourceSecurityGroupId": Match.any_value(),
    }))


# --- The box boots the container: UserData wires the image + DB + S3 + Bedrock ---------------

def test_lite_userdata_pulls_the_image_and_runs_compose():
    # The box runs the SAME image as prod (built via DockerImageAsset → ECR), pulled + run via
    # docker compose. UserData must reference docker + the compose up. It's Fn::Base64-wrapped in
    # the template (often over an Fn::Join of literal parts + Ref/GetAtt tokens); flatten + assert.
    t = _lite_template()
    instances = t.find_resources("AWS::EC2::Instance")
    (inst,) = instances.values()
    ud = inst["Properties"]["UserData"]
    # UserData is {"Fn::Base64": <string-or-join>}. Flatten any Fn::Join to the literal parts.
    raw = ud["Fn::Base64"]

    def _flatten(node) -> str:
        if isinstance(node, str):
            return node
        if isinstance(node, dict):
            if "Fn::Join" in node:
                _sep, parts = node["Fn::Join"]
                return "".join(_flatten(p) for p in parts)
            return " "  # a token (Ref/GetAtt) — a non-empty placeholder
        if isinstance(node, list):
            return "".join(_flatten(p) for p in node)
        return str(node)

    script = _flatten(raw)
    assert "docker" in script, "UserData must install/use Docker"
    assert "compose" in script, "UserData must run docker compose"
    assert "ecr" in script.lower(), "UserData must log in to ECR to pull the image"
    assert "STOA_STORAGE_PROVIDER" in script and "s3" in script, "must set S3 storage"
    assert "STOA_LLM_PROVIDER" in script, "must set the LLM provider (bedrock via instance role)"
    assert "sslip.io" in script or "STOA_DOMAIN" in script or "DOMAIN" in script, (
        "UserData must derive a DOMAIN for Caddy auto-HTTPS")
    # secretsmanager fetch for the DB creds (the box has no plaintext DB password baked in).
    assert "secretsmanager" in script.lower(), "UserData must fetch the DB secret at boot"


def test_lite_outputs_the_app_url_and_bucket():
    t = _lite_template()
    assert t.find_outputs("AppUrl"), "the HTTPS URL to open"
    assert t.find_outputs("ElasticIp"), "the EIP to point DNS at"
    assert t.find_outputs("BucketName")


def test_lite_custom_domain_context_flows_into_userdata():
    # -c domain=stoa.example.com bakes that domain into the box's Caddy config (real cert on a
    # real name); without it the box defaults to <eip>.sslip.io (zero-DNS real HTTPS).
    t = _lite_template({"domain": "stoa.example.com"})
    instances = t.find_resources("AWS::EC2::Instance")
    (inst,) = instances.values()
    raw = inst["Properties"]["UserData"]["Fn::Base64"]

    def _flatten(node) -> str:
        if isinstance(node, str):
            return node
        if isinstance(node, dict):
            if "Fn::Join" in node:
                return "".join(_flatten(p) for p in node["Fn::Join"][1])
            return " "
        if isinstance(node, list):
            return "".join(_flatten(p) for p in node)
        return str(node)

    assert "stoa.example.com" in _flatten(raw)
