import aws_cdk as cdk
from aws_cdk.assertions import Template

from stoa_infra.stoa_stack import StoaStack


def _template() -> Template:
    app = cdk.App(context={"allowedIp": "203.0.113.7/32", "arch": "arm64"})
    stack = StoaStack(app, "TestStoaStack",
                      env=cdk.Environment(account="111111111111", region="us-west-2"))
    return Template.from_stack(stack)


# The ALB/SG/service assertions need the same IP-locked stack — reuse the base helper (DRY).
_template_with_ip = _template


def _template_with_auth() -> Template:
    # auth mode now requires an origin-verify secret (the X-Origin-Verify shared header that lets
    # the ALB trust only OUR CloudFront); pass a fixed test value so synth is deterministic.
    app = cdk.App(context={"allowedIp": "203.0.113.7/32", "arch": "arm64", "auth": "true",
                           "originSecret": "test-secret"})
    stack = StoaStack(app, "TestStoaStackAuth",
                      env=cdk.Environment(account="111111111111", region="us-west-2"))
    return Template.from_stack(stack)


def _template_with_domain() -> Template:
    # The domain-ready seam: bring your own FQDN + ACM cert with no code change.
    app = cdk.App(context={"allowedIp": "203.0.113.7/32", "arch": "arm64", "auth": "true",
                           "originSecret": "test-secret",
                           "domain": "stoa.example.com",
                           "certArn": "arn:aws:acm:us-east-1:111111111111:certificate/abc-123"})
    stack = StoaStack(app, "TestStoaStackDomain",
                      env=cdk.Environment(account="111111111111", region="us-west-2"))
    return Template.from_stack(stack)


def test_no_cognito_by_default():
    # Default deploy (no -c auth) provisions NO Cognito — auth is opt-in at the infra level.
    _template().resource_count_is("AWS::Cognito::UserPool", 0)


def test_no_cloudfront_by_default():
    # The no-auth default stays lean: CloudFront is only the auth-serving HTTPS path.
    _template().resource_count_is("AWS::CloudFront::Distribution", 0)


def test_auth_flag_provisions_cognito_userpool_and_client():
    t = _template_with_auth()
    t.resource_count_is("AWS::Cognito::UserPool", 1)
    t.resource_count_is("AWS::Cognito::UserPoolClient", 1)


def test_auth_flag_provisions_one_cloudfront_distribution():
    # HTTPS via CloudFront in front of the ALB — the __Host- cookie needs a real HTTPS origin.
    _template_with_auth().resource_count_is("AWS::CloudFront::Distribution", 1)


def test_auth_cloudfront_is_https_dynamic_and_forwards_all_but_host():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    t.has_resource_properties("AWS::CloudFront::Distribution", Match.object_like({
        "DistributionConfig": Match.object_like({
            "DefaultCacheBehavior": Match.object_like({
                "ViewerProtocolPolicy": "redirect-to-https",
                # CACHING_DISABLED (dynamic auth app) + AllViewerExceptHostHeader (forward cookies/
                # auth headers/query, drop Host so ALB routing / the CF cert don't break).
                "CachePolicyId": "4135ea2d-6df8-44a3-9df3-4b5a84be39ad",
                "OriginRequestPolicyId": "b689b0a8-53d0-40ab-baf2-68738e2966ac",
            }),
            "Origins": Match.array_with([
                Match.object_like({
                    "CustomOriginConfig": Match.object_like({"OriginProtocolPolicy": "http-only"}),
                }),
            ]),
        }),
    }))


def test_auth_plumbs_cognito_client_secret_into_container_secrets():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # The client secret is a real ECS container secret (it was a documented boot-blocking gap).
    t.has_resource_properties("AWS::ECS::TaskDefinition", {
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Secrets": Match.array_with([
                    Match.object_like({"Name": "STOA_AUTH_OIDC_CLIENT_SECRET"}),
                ]),
            }),
        ]),
    })
    # CDK provisions a Custom::DescribeCognitoUserPoolClient CR to read the secret at deploy time,
    # and a Secrets Manager secret populated with it — no plaintext secret in the template.
    t.resource_count_is("Custom::DescribeCognitoUserPoolClient", 1)


def test_auth_redirect_url_references_the_cloudfront_distribution():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # STOA_AUTH_OIDC_REDIRECT_URL must be built from the distribution's domain (a Fn::GetAtt token)
    # so it matches BOTH the container's public origin AND the Cognito client callback URL.
    t.has_resource_properties("AWS::ECS::TaskDefinition", {
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Environment": Match.array_with([
                    Match.object_like({
                        "Name": "STOA_AUTH_OIDC_REDIRECT_URL",
                        "Value": {"Fn::Join": ["", Match.array_with([
                            {"Fn::GetAtt": [Match.string_like_regexp("StoaCdn.*"), "DomainName"]},
                        ])]},
                    }),
                ]),
            }),
        ]),
    })
    # The Cognito client registers that same callback URL (chicken-and-egg closed at synth).
    t.has_resource_properties("AWS::Cognito::UserPoolClient", Match.object_like({
        "CallbackURLs": Match.array_with([
            {"Fn::Join": ["", Match.array_with([
                {"Fn::GetAtt": [Match.string_like_regexp("StoaCdn.*"), "DomainName"]},
            ])]},
        ]),
    }))


def test_auth_sets_public_origin_env_to_the_cloudfront_origin():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # The CSRF Origin check needs the BROWSER-facing origin (https://<cf-domain>), not the internal
    # ALB origin it sees behind CloudFront (AllViewerExceptHostHeader strips Host + plain-HTTP CF->ALB
    # leg). STOA_AUTH_PUBLIC_ORIGIN must be the CloudFront distribution origin: https:// joined to the
    # distribution's DomainName token (same token the redirect URL is built from — they can't drift).
    t.has_resource_properties("AWS::ECS::TaskDefinition", {
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Environment": Match.array_with([
                    Match.object_like({
                        "Name": "STOA_AUTH_PUBLIC_ORIGIN",
                        "Value": {"Fn::Join": ["", Match.array_with([
                            {"Fn::GetAtt": [Match.string_like_regexp("StoaCdn.*"), "DomainName"]},
                        ])]},
                    }),
                ]),
            }),
        ]),
    })


def test_auth_sets_mcp_allowed_hosts_to_wildcard():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # The MCP SDK's DNS-rebinding Host check defaults to localhost-only and 421s the non-localhost
    # Host that CloudFront->ALB forwards (the 2026-07-09 hotfix). Behind the CDN the app can't predict
    # the exact forwarded Host, and the endpoint is already gated by CloudFront X-Origin-Verify + the
    # ALB SG (CloudFront prefix list) + PAT auth — so we set the allowlist to "*" (allow any Host) and
    # rely on those three layers. This asserts the task ships that env var, so a real MCP client's
    # forwarded Host isn't rejected 421 at the transport.
    t.has_resource_properties("AWS::ECS::TaskDefinition", {
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Environment": Match.array_with([
                    Match.object_like({
                        "Name": "STOA_MCP_ALLOWED_HOSTS",
                        "Value": "*",
                    }),
                ]),
            }),
        ]),
    })


def test_single_user_does_not_set_mcp_allowed_hosts():
    # Inverse of the auth test above: in single-user (non-auth) mode, STOA_MCP_ALLOWED_HOSTS must be
    # ABSENT from the container env, so the app keeps the MCP SDK's safe localhost-only Host check.
    # If "*" ever leaked into non-auth env it would be an unauthenticated (none-mode mount) + any-Host
    # /mcp — the one dangerous combination. Walk every task-def container's Environment and assert no
    # entry is named STOA_MCP_ALLOWED_HOSTS.
    t = _template()
    task_defs = t.find_resources("AWS::ECS::TaskDefinition")
    assert task_defs, "expected an ECS task definition in the single-user template"
    for logical_id, td in task_defs.items():
        for container in td["Properties"].get("ContainerDefinitions", []):
            for env in container.get("Environment", []):
                assert env.get("Name") != "STOA_MCP_ALLOWED_HOSTS", (
                    f"STOA_MCP_ALLOWED_HOSTS must NOT be set in single-user mode (found in "
                    f"{logical_id}) — unauthenticated + any-Host /mcp is the dangerous combination")


def test_auth_alb_ingress_is_cloudfront_prefix_list_not_single_ip():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # Multi-user-accessible but only via CloudFront: the ALB admits the CloudFront origin-facing
    # managed prefix list, NOT a single /32 and NOT 0.0.0.0/0. auth is the access control now.
    t.has_resource_properties("AWS::EC2::SecurityGroupIngress", Match.object_like({
        "SourcePrefixListId": Match.any_value(),
        "FromPort": 80,
    }))
    # And crucially: no /32 CIDR ingress on port 80 anywhere in the auth stack.
    ingresses = t.find_resources("AWS::EC2::SecurityGroupIngress")
    for props in (v["Properties"] for v in ingresses.values()):
        if props.get("FromPort") == 80 and "CidrIp" in props:
            assert not props["CidrIp"].endswith("/32"), (
                "auth mode must not lock the ALB to a single IP — CloudFront prefix list only")


def test_auth_alb_listener_default_action_is_fixed_403():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # Origin-bypass fix: the ALB listener's DEFAULT action refuses everything (fixed 403) — a direct
    # hit or an attacker's CloudFront without our secret header gets nothing.
    t.has_resource_properties("AWS::ElasticLoadBalancingV2::Listener", Match.object_like({
        "DefaultActions": Match.array_with([
            Match.object_like({
                "Type": "fixed-response",
                "FixedResponseConfig": Match.object_like({"StatusCode": "403"}),
            }),
        ]),
    }))


def test_auth_alb_forward_rule_requires_origin_verify_header():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # A higher-priority listener rule forwards to the target group ONLY when X-Origin-Verify matches
    # the value OUR CloudFront injects — so the app is reachable exclusively through our CDN.
    t.has_resource_properties("AWS::ElasticLoadBalancingV2::ListenerRule", Match.object_like({
        "Conditions": Match.array_with([
            Match.object_like({
                "Field": "http-header",
                "HttpHeaderConfig": Match.object_like({
                    "HttpHeaderName": "X-Origin-Verify",
                    "Values": Match.array_with(["test-secret"]),
                }),
            }),
        ]),
        "Actions": Match.array_with([
            Match.object_like({"Type": "forward"}),
        ]),
    }))


def test_auth_cloudfront_origin_carries_the_origin_verify_header():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # OUR CloudFront injects the X-Origin-Verify header on every request to the ALB origin — the
    # matching half of the ALB rule above. (The value is a plain string by CloudFront-origin-header
    # necessity — CloudFront can't resolve a Secrets Manager ref here; accepted, it only grants
    # ALB access, data stays Cognito-gated.)
    t.has_resource_properties("AWS::CloudFront::Distribution", Match.object_like({
        "DistributionConfig": Match.object_like({
            "Origins": Match.array_with([
                Match.object_like({
                    "OriginCustomHeaders": Match.array_with([
                        Match.object_like({
                            "HeaderName": "X-Origin-Verify",
                            "HeaderValue": "test-secret",
                        }),
                    ]),
                }),
            ]),
        }),
    }))


def test_auth_cognito_pool_has_password_policy_and_mfa():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # Explicit password policy (min 12, lower+upper+digits) and optional TOTP MFA (no SMS).
    t.has_resource_properties("AWS::Cognito::UserPool", Match.object_like({
        "Policies": Match.object_like({
            "PasswordPolicy": Match.object_like({
                "MinimumLength": 12,
                "RequireLowercase": True,
                "RequireUppercase": True,
                "RequireNumbers": True,
            }),
        }),
        "MfaConfiguration": "OPTIONAL",
        "EnabledMfas": ["SOFTWARE_TOKEN_MFA"],
    }))


def test_auth_session_secret_is_64_chars_no_punctuation():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # The session-signing secret gets a 64-char, punctuation-free value (margin over the 32 default;
    # no shell/encoding surprises in the cookie key). Two Secrets Manager secrets carry a
    # GenerateSecretString (session + the auto-generated DB secret) — assert one is the 64-char one.
    secrets = t.find_resources("AWS::SecretsManager::Secret")
    gens = [s["Properties"].get("GenerateSecretString", {}) for s in secrets.values()]
    assert any(
        g.get("PasswordLength") == 64 and g.get("ExcludePunctuation") is True for g in gens), (
        "expected a 64-char, punctuation-excluded session-signing secret")


def test_auth_outputs_the_shareable_cloudfront_url_and_userpool():
    t = _template_with_auth()
    assert t.find_outputs("AppUrl"), "the HTTPS URL for multi-user/auth mode"
    assert t.find_outputs("CloudFrontDomain")
    assert t.find_outputs("UserPoolId")


def test_custom_domain_seam_attaches_domain_and_cert_no_code_change():
    from aws_cdk.assertions import Match
    t = _template_with_domain()
    # -c domain + -c certArn attach to CloudFront so a real domain drops in later with no edits.
    t.has_resource_properties("AWS::CloudFront::Distribution", Match.object_like({
        "DistributionConfig": Match.object_like({
            "Aliases": ["stoa.example.com"],
            "ViewerCertificate": Match.object_like({
                "AcmCertificateArn": "arn:aws:acm:us-east-1:111111111111:certificate/abc-123",
            }),
        }),
    }))
    # And the redirect URL + public origin use the custom domain (static strings, not the CF token).
    t.has_resource_properties("AWS::ECS::TaskDefinition", {
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Environment": Match.array_with([
                    Match.object_like({
                        "Name": "STOA_AUTH_OIDC_REDIRECT_URL",
                        "Value": "https://stoa.example.com/api/auth/callback",
                    }),
                    Match.object_like({
                        "Name": "STOA_AUTH_PUBLIC_ORIGIN",
                        "Value": "https://stoa.example.com",
                    }),
                ]),
            }),
        ]),
    })


def test_auth_wires_cognito_logout_url():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # RP-initiated logout: the app needs the Cognito hosted-UI /logout URL (Cognito omits
    # end_session_endpoint), auto-derived from the SAME stoa-{account}-{region} prefix as the hosted
    # domain so the two can't drift. The synth env pins account 111111111111 / region us-west-2, so
    # this renders as a plain literal string (not a Fn::GetAtt token) — assert it exactly.
    t.has_resource_properties("AWS::ECS::TaskDefinition", {
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Environment": Match.array_with([
                    Match.object_like({
                        "Name": "STOA_AUTH_OIDC_LOGOUT_URL",
                        "Value": "https://stoa-111111111111-us-west-2.auth.us-west-2.amazoncognito.com/logout",
                    }),
                ]),
            }),
        ]),
    })


def test_auth_flag_sets_oidc_env_on_container():
    from aws_cdk.assertions import Match
    t = _template_with_auth()
    # The app container gets STOA_AUTH_MODE=oidc when auth is enabled.
    t.has_resource_properties("AWS::ECS::TaskDefinition", {
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Environment": Match.array_with([
                    Match.object_like({"Name": "STOA_AUTH_MODE", "Value": "oidc"}),
                ]),
            }),
        ]),
    })


def test_default_region_constant_is_us_west_2():
    from stoa_infra.stoa_stack import DEFAULT_REGION
    assert DEFAULT_REGION == "us-west-2"


def test_creates_s3_bucket():
    _template().resource_count_is("AWS::S3::Bucket", 1)


def test_creates_aurora_serverless_v2_postgres():
    t = _template()
    t.has_resource_properties("AWS::RDS::DBCluster", {"Engine": "aurora-postgresql"})


# Aurora PostgreSQL minors reaching end of standard support on 2026-05-31. A fresh `cdk deploy`
# or snapshot restore on any of these after the cutoff would fail to create — so the pinned engine
# version must stay clear of them.
_DEPRECATED_PG_MINORS = {"14.13", "14.15", "15.8", "16.4", "16.6"}


def test_aurora_engine_version_is_not_a_deprecated_minor():
    t = _template()
    clusters = t.find_resources("AWS::RDS::DBCluster")
    versions = [c["Properties"]["EngineVersion"] for c in clusters.values()]
    assert versions, "expected an Aurora DB cluster with a pinned EngineVersion"
    for v in versions:
        assert v not in _DEPRECATED_PG_MINORS, (
            f"Aurora engine {v} reaches end of standard support 2026-05-31 — bump the pin")
        assert v.startswith("16."), f"expected a Postgres 16.x minor, got {v}"


def test_db_is_encrypted_and_backed_up():
    from aws_cdk.assertions import Match
    t = _template()
    t.has_resource_properties("AWS::RDS::DBCluster", Match.object_like({
        "StorageEncrypted": True,
        "BackupRetentionPeriod": 7,
    }))


def test_bedrock_policy_is_invoke_only_across_all_models_not_per_model_allowlist():
    from aws_cdk.assertions import Match
    t = _template()
    # Product decision: do NOT gate models via IAM below what the AWS account itself can reach.
    # The task role may INVOKE any Bedrock model/inference-profile the account has enabled —
    # the Bedrock console "model access" setting is the real boundary, and the app keeps its
    # curated default-model list separately. So the grant is INVOKE-ONLY (never bedrock:*,
    # never manage/train/delete) but broadened to ALL foundation-models + ALL inference-profiles
    # in this account, any region. This restores the fast-tier (haiku) DESCRIBE/CONTEXTUALIZE
    # path that an earlier opus-only over-trim broke, and means switching the per-stage model in
    # Settings never requires an infra change.
    #
    # Locate the Bedrock statement (the one whose actions are the two invoke actions) and assert
    # its shape exactly: exactly the two invoke actions (no admin/list/manage), and both broad ARNs.
    policies = t.find_resources("AWS::IAM::Policy")
    invoke_only = {"bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"}
    bedrock_stmts = []
    for logical_id, policy in policies.items():
        for stmt in policy["Properties"]["PolicyDocument"]["Statement"]:
            actions = stmt.get("Action", [])
            if isinstance(actions, str):
                actions = [actions]
            if any(str(a).startswith("bedrock:") for a in actions):
                bedrock_stmts.append((logical_id, stmt, actions))

    assert bedrock_stmts, "expected a Bedrock invoke policy statement in the template"
    for logical_id, stmt, actions in bedrock_stmts:
        # INVOKE-ONLY: exactly the two invoke actions, nothing else (no bedrock:*, no management).
        assert set(actions) == invoke_only, (
            f"Bedrock policy {logical_id} must grant EXACTLY the two invoke actions "
            f"(invoke-only, no admin/list/manage), got {actions}")
        assert len(actions) == 2, (
            f"Bedrock policy {logical_id} must have exactly 2 actions, got {actions}")

    # Resources: ALL foundation-models (empty account segment, any region) AND ALL
    # inference-profiles scoped to THIS account (any region). Assert both broad ARN shapes are
    # granted and that no per-model opus allowlist survives.
    t.has_resource_properties("AWS::IAM::Policy", {
        "PolicyDocument": Match.object_like({
            "Statement": Match.array_with([
                Match.object_like({
                    "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                    "Effect": "Allow",
                    "Resource": Match.array_with([
                        # foundation-model ARNs have NO account id → empty '::' segment, any region.
                        "arn:aws:bedrock:*::foundation-model/*",
                    ]),
                })
            ])
        })
    })
    # The inference-profile ARN carries THIS account id (any region, wildcard profile). With a
    # concrete account in the synth env it renders as a literal string
    # (arn:aws:bedrock:*:<account>:inference-profile/*), so assert the shape via regexp.
    t.has_resource_properties("AWS::IAM::Policy", {
        "PolicyDocument": Match.object_like({
            "Statement": Match.array_with([
                Match.object_like({
                    "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                    "Effect": "Allow",
                    "Resource": Match.array_with([
                        Match.string_like_regexp(
                            r"^arn:aws:bedrock:\*:\d+:inference-profile/\*$"),
                    ]),
                })
            ])
        })
    })
    # Belt-and-suspenders: no Bedrock policy anywhere carries bedrock:* or a representative
    # management action, and the old opus-specific per-model ARN allowlist is gone.
    for logical_id, stmt, actions in bedrock_stmts:
        for banned in ("bedrock:*", "bedrock:CreateModelCustomizationJob",
                       "bedrock:DeleteModelInvocationLoggingConfiguration"):
            assert banned not in actions, (
                f"{banned} must NOT be granted (found in policy {logical_id}) — the task role's "
                "Bedrock access is invoke-only")
        resources = stmt.get("Resource", [])
        if isinstance(resources, str):
            resources = [resources]
        for res in resources:
            # No surviving per-model opus pin (foundation-model/* and profile/* are the only shapes).
            if isinstance(res, str):
                assert "claude-opus-4-8" not in res, (
                    f"stale opus-specific ARN {res} in policy {logical_id} — grant is now "
                    "all-models invoke-only, not a per-model allowlist")


def test_task_role_s3_policy_is_least_privilege_no_object_lock():
    from aws_cdk.assertions import Match
    t = _template()
    # Red-team finding: the app's ECS TASK ROLE (its runtime identity = the blast radius if the app
    # is compromised) must grant ONLY the S3 ops the storage provider actually uses —
    # put/get/head/delete → GetObject (covers get+head) + PutObject + DeleteObject on the object ARN.
    # The old bucket.grant_read_write() over-granted object-lock (PutObjectLegalHold/PutObjectRetention),
    # version/object tagging, List*, and Abort*. Assert the EXACT scoped action list (this fails on the
    # broad grant) AND that no S3 policy statement anywhere carries the object-lock actions.
    t.has_resource_properties("AWS::IAM::Policy", {
        "PolicyDocument": Match.object_like({
            "Statement": Match.array_with([
                Match.object_like({
                    # Exact list — object-lock/tagging/list/abort are absent by construction.
                    "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                    "Effect": "Allow",
                    "Resource": {"Fn::Join": ["", Match.array_with([
                        {"Fn::GetAtt": [Match.string_like_regexp("StoaBucket.*"), "Arn"]},
                        "/*",
                    ])]},
                })
            ])
        })
    })
    # Belt-and-suspenders: assert the object-lock actions appear in NO IAM policy in the template
    # (guards against them leaking back via a broad grant on any role).
    policies = t.find_resources("AWS::IAM::Policy")
    for logical_id, policy in policies.items():
        for stmt in policy["Properties"]["PolicyDocument"]["Statement"]:
            actions = stmt.get("Action", [])
            if isinstance(actions, str):
                actions = [actions]
            for banned in ("s3:PutObjectLegalHold", "s3:PutObjectRetention",
                           "s3:PutObjectVersionTagging", "s3:*"):
                assert banned not in actions, (
                    f"{banned} must not be granted (found in policy {logical_id}) — "
                    "the task role's S3 access is least-privilege get/put/delete only")


def test_vpc_has_one_nat_gateway():
    _template().resource_count_is("AWS::EC2::NatGateway", 1)


def test_vpc_has_s3_gateway_endpoint():
    from aws_cdk.assertions import Match
    t = _template()
    t.has_resource_properties("AWS::EC2::VPCEndpoint", Match.object_like({
        "VpcEndpointType": "Gateway",
    }))


def test_creates_ecs_cluster():
    _template().resource_count_is("AWS::ECS::Cluster", 1)


def test_task_definition_injects_db_secret_and_region():
    from aws_cdk.assertions import Match
    t = _template()
    t.has_resource_properties("AWS::ECS::TaskDefinition", Match.object_like({
        "ContainerDefinitions": Match.array_with([
            Match.object_like({
                "Environment": Match.array_with([
                    Match.object_like({"Name": "STOA_AWS_REGION", "Value": "us-west-2"}),
                    Match.object_like({"Name": "STOA_STORAGE_PROVIDER", "Value": "s3"}),
                    Match.object_like({"Name": "STOA_LLM_PROVIDER", "Value": "bedrock"}),
                ]),
                "Secrets": Match.array_with([
                    Match.object_like({"Name": "STOA_DB_HOST"}),
                    Match.object_like({"Name": "STOA_DB_PASSWORD"}),
                ]),
            })
        ])
    }))


def test_creates_internet_facing_alb():
    from aws_cdk.assertions import Match
    t = _template_with_ip()
    t.has_resource_properties("AWS::ElasticLoadBalancingV2::LoadBalancer",
                              Match.object_like({"Scheme": "internet-facing"}))


def test_alb_sg_admits_only_the_allowed_ip():
    from aws_cdk.assertions import Match
    t = _template_with_ip()
    t.has_resource_properties("AWS::EC2::SecurityGroup", Match.object_like({
        "SecurityGroupIngress": Match.array_with([
            Match.object_like({"CidrIp": "203.0.113.7/32", "FromPort": 80}),
        ])
    }))


def test_no_auth_still_requires_allowed_ip():
    # In single-user mode the IP lock is the only boundary — fail loud if it's missing.
    import pytest
    app = cdk.App(context={"arch": "arm64"})  # no allowedIp, no auth
    with pytest.raises(ValueError, match="allowedIp"):
        StoaStack(app, "TestStoaNoIp",
                  env=cdk.Environment(account="111111111111", region="us-west-2"))


def test_auth_mode_does_not_require_allowed_ip():
    # With auth + CloudFront, login is the access control, so allowedIp is no longer mandatory.
    app = cdk.App(context={"arch": "arm64", "auth": "true",
                           "originSecret": "test-secret"})  # no allowedIp
    stack = StoaStack(app, "TestStoaAuthNoIp",
                      env=cdk.Environment(account="111111111111", region="us-west-2"))
    t = Template.from_stack(stack)
    t.resource_count_is("AWS::CloudFront::Distribution", 1)


def test_auth_mode_requires_origin_secret():
    # Origin-bypass fix: auth mode must fail loud without -c originSecret (else the ALB would have
    # no X-Origin-Verify value to trust and synth would rotate a nondeterministic one). Mirrors the
    # allowedIp fail-loud guard in single-user mode.
    import pytest
    app = cdk.App(context={"arch": "arm64", "auth": "true"})  # no originSecret
    with pytest.raises(ValueError, match="originSecret"):
        StoaStack(app, "TestStoaAuthNoOriginSecret",
                  env=cdk.Environment(account="111111111111", region="us-west-2"))


def test_target_group_health_check_is_api_health():
    from aws_cdk.assertions import Match
    t = _template_with_ip()
    t.has_resource_properties("AWS::ElasticLoadBalancingV2::TargetGroup",
                              Match.object_like({"HealthCheckPath": "/api/health"}))


def test_service_desired_count_is_one():
    from aws_cdk.assertions import Match
    t = _template_with_ip()
    t.has_resource_properties("AWS::ECS::Service", Match.object_like({"DesiredCount": 1}))


def test_outputs_alb_url():
    t = _template()
    outputs = t.find_outputs("AlbUrl")
    assert outputs  # the URL the user hits
