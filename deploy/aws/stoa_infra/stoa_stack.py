import aws_cdk as cdk
from aws_cdk import (
    aws_certificatemanager as acm,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as cloudfront_origins,
    aws_cognito as cognito,
    aws_ec2 as ec2,
    aws_ecr_assets as ecr_assets,
    aws_ecs as ecs,
    aws_elasticloadbalancingv2 as elbv2,
    aws_iam as iam,
    aws_logs as logs,
    aws_rds as rds,
    aws_s3 as s3,
    aws_secretsmanager as secretsmanager,
)
from constructs import Construct

DEFAULT_REGION = "us-west-2"  # Bedrock (Opus 4.8 + Titan v2) lives here


class StoaStack(cdk.Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        vpc = ec2.Vpc(
            self, "StoaVpc",
            max_azs=2,
            nat_gateways=1,  # single NAT — Fargate egress to Bedrock/ECR/Secrets/Logs
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="Public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24),
                ec2.SubnetConfiguration(
                    name="Private", subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS, cidr_mask=24),
                ec2.SubnetConfiguration(
                    name="Isolated", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24),
            ],
        )
        # S3 traffic (the brain bundle) skips the NAT via a free gateway endpoint.
        vpc.add_gateway_endpoint("S3Endpoint", service=ec2.GatewayVpcEndpointAwsService.S3)

        bucket = s3.Bucket(
            self, "StoaBucket",
            versioned=True,  # raw sources are immutable; keep history
            removal_policy=cdk.RemovalPolicy.RETAIN,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
        )

        db = rds.DatabaseCluster(
            self, "StoaDb",
            engine=rds.DatabaseClusterEngine.aurora_postgres(
                # 16.4 (and 16.6) reach end of standard support 2026-05-31 — pin a supported 16.x
                # minor so a fresh `cdk deploy` / snapshot restore keeps working past the cutoff.
                # The running instance has auto_minor_version_upgrade=True, so this is a minor bump
                # consistent with how AWS upgrades it in-place.
                version=rds.AuroraPostgresEngineVersion.VER_16_11,
            ),
            serverless_v2_min_capacity=0.5,
            serverless_v2_max_capacity=2,
            # auto_minor_version_upgrade lives on the instance, not the cluster.
            writer=rds.ClusterInstance.serverless_v2("Writer", auto_minor_version_upgrade=True),
            vpc=vpc,
            # Keep the database off any egress path — place it in the isolated tier.
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            default_database_name="stoa",
            credentials=rds.Credentials.from_generated_secret("stoa"),
            storage_encrypted=True,                                   # at-rest encryption (AWS-owned key, free)
            backup=rds.BackupProps(retention=cdk.Duration.days(7)),   # 7-day automated backups
            removal_policy=cdk.RemovalPolicy.SNAPSHOT,
        )

        app_role = iam.Role(
            self, "StoaAppRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
        )
        # Scope the app's S3 access to EXACTLY the ops the storage provider uses, not the broad set
        # CDK's grant_read_write() expands to. The provider (backend/stoa/providers/storage.py) does
        # only put_object / get_object / head_object / delete_object — so GetObject (covers get+head),
        # PutObject, and DeleteObject on the OBJECT ARN (<bucket>/*) is the whole surface. It never
        # lists the bucket (no s3:ListBucket needed — heading/getting a KNOWN key doesn't require it),
        # uses no object-lock (no PutObjectLegalHold/PutObjectRetention), and no object/version
        # tagging. grant_read_write() would have added all of those plus List*/Abort* — surplus that
        # widens the blast radius if the app is compromised (the ECS task role IS the running app's
        # identity). The bucket is SSE-S3 (S3_MANAGED, AWS-managed key above), NOT KMS, so no kms:*
        # grant is required — S3 handles decryption transparently for the AES256 default key.
        # (Same least-privilege posture as the BedrockInvoke policy below; red-team finding.)
        app_role.attach_inline_policy(
            iam.Policy(
                self, "AppS3Access",
                statements=[
                    iam.PolicyStatement(
                        effect=iam.Effect.ALLOW,
                        actions=["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                        resources=[bucket.arn_for_objects("*")],
                    )
                ],
            )
        )
        db.secret.grant_read(app_role)
        # Bedrock grant: INVOKE-ONLY, across ALL foundation models + inference profiles the account
        # can reach — NOT a hardcoded per-model allowlist. Product decision: do not gate models via
        # IAM below what the AWS account itself has enabled. The Bedrock console "model access"
        # setting is the real boundary; the app keeps its curated default-model list separately, so
        # switching the per-stage model in Settings (e.g. opus for DESCRIBE, the fast-tier haiku for
        # CONTEXTUALIZE) never requires an infra change. An earlier over-trim pinned this to opus-4-8
        # + titan-v2 only, which broke the fast-tier haiku DESCRIBE/CONTEXTUALIZE path (AccessDenied);
        # this restores it. The blast radius stays tight: the task role can INVOKE models, never
        # manage/train/list/delete Bedrock resources (no bedrock:* / admin actions). foundation-model
        # ARNs carry NO account id (empty '::' segment); inference-profile ARNs DO, so those are scoped
        # to this account. Both region segments are '*' because us-* cross-region inference profiles
        # route InvokeModel to the underlying foundation model in multiple regions.
        app_role.attach_inline_policy(
            iam.Policy(
                self, "BedrockInvoke",
                statements=[
                    iam.PolicyStatement(
                        effect=iam.Effect.ALLOW,
                        # The app's only generation path is converse_stream() →
                        # InvokeModelWithResponseStream; embeddings use invoke_model →
                        # InvokeModel. (No plain Converse call exists, so it isn't granted.)
                        actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                        resources=[
                            "arn:aws:bedrock:*::foundation-model/*",
                            f"arn:aws:bedrock:*:{self.account}:inference-profile/*",
                        ],
                    )
                ],
            )
        )

        # --- Compute: ECS Fargate (desired count 1; single-user) ---
        arch = self.node.try_get_context("arch") or "arm64"
        cpu_arch = ecs.CpuArchitecture.ARM64 if arch == "arm64" else ecs.CpuArchitecture.X86_64
        asset_platform = (
            ecr_assets.Platform.LINUX_ARM64 if arch == "arm64" else ecr_assets.Platform.LINUX_AMD64
        )

        cluster = ecs.Cluster(self, "StoaCluster", vpc=vpc)

        exec_role = iam.Role(
            self, "StoaExecRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "service-role/AmazonECSTaskExecutionRolePolicy")
            ],
        )

        task = ecs.FargateTaskDefinition(
            self, "StoaTask",
            cpu=512,
            memory_limit_mib=1024,
            task_role=app_role,        # existing role: S3 get/put/delete + DB-secret read + Bedrock
            execution_role=exec_role,  # ECR pull + CloudWatch Logs
            runtime_platform=ecs.RuntimePlatform(
                cpu_architecture=cpu_arch,
                operating_system_family=ecs.OperatingSystemFamily.LINUX,
            ),
        )

        # Build & push the full-stack image on `cdk deploy` (no manual ECR).
        image = ecs.ContainerImage.from_asset(
            "../..",                    # oss/ root (deploy/aws/ is two levels down)
            file="backend/Dockerfile",
            platform=asset_platform,
        )

        # --- Access mode: single-user IP lock (default) vs multi-user (auth) mode (-c auth=true).
        # Off by default → no Cognito, no CloudFront, byte-identical to the single-user instance.
        auth_enabled = str(self.node.try_get_context("auth") or "").lower() in ("1", "true", "yes")

        # Domain-ready seam: bring your own domain + ACM cert later with NO code change, just
        #   -c domain=stoa.example.com -c certArn=arn:aws:acm:us-east-1:...:certificate/...
        # When both are set they attach to the CloudFront distribution; when absent (the default),
        # CloudFront serves on its own *.cloudfront.net domain with the free default cert.
        # NOTE: a CloudFront custom-domain cert MUST live in us-east-1 regardless of stack region.
        custom_domain = self.node.try_get_context("domain") or None
        custom_cert_arn = self.node.try_get_context("certArn") or None
        has_custom_domain = bool(custom_domain and custom_cert_arn)

        alb_sg = ec2.SecurityGroup(self, "AlbSg", vpc=vpc, allow_all_outbound=True)
        svc_sg = ec2.SecurityGroup(self, "ServiceSg", vpc=vpc, allow_all_outbound=True)

        # The internet-facing ALB is created up front (no service yet — targets are added later),
        # so the CloudFront distribution can reference it and hand back its domain token BEFORE the
        # Cognito client is built (the client's OIDC callback URL must equal the public origin).
        alb = elbv2.ApplicationLoadBalancer(
            self, "StoaAlb", vpc=vpc, internet_facing=True, security_group=alb_sg)
        listener = alb.add_listener("Http", port=80, open=False)  # open=False: we own the SG rules

        # --- Origin-bypass defense (auth mode): X-Origin-Verify shared secret ---------------------
        # The SG admits the SHARED com.amazonaws.global.cloudfront.origin-facing prefix list, which
        # lists EVERY CloudFront edge — so any attacker's CloudFront distribution pointed at our
        # ALB's public DNS would otherwise reach the app over plaintext HTTP (the classic
        # CloudFront→ALB origin bypass). We close it the standard way: OUR CloudFront injects a
        # secret request header (X-Origin-Verify) that only we know, and the ALB listener forwards
        # to the app ONLY when that header matches, returning 403 to everything else. So the ALB
        # trusts CloudFront edges (SG) AND only-our-CloudFront (header) — defense in depth.
        #
        # Sourcing the secret (see the README in this folder): read it from CDK context
        # (`-c originSecret=…`) so synth is DETERMINISTIC — the same value every `cdk deploy`, so
        # re-deploys don't rotate the header (which would force a CloudFront + listener-rule update
        # churn). deploy.sh reads $ORIGIN_SECRET from the environment; for a stable instance it MUST
        # be pinned (e.g. `ORIGIN_SECRET=…`) so re-deploys reuse it. Fail loud if it's missing
        # (mirrors how single-user mode requires allowedIp) rather than silently generating a
        # nondeterministic value that rotates on every synth.
        #
        # TRADEOFF (accepted): CloudFront custom origin headers only accept a PLAIN STRING at synth —
        # CloudFront does NOT resolve a Secrets Manager {{resolve}}/GetAtt token in an origin header —
        # so this value necessarily lands in the template in plaintext. That's acceptable here: it is
        # a shared ORIGIN secret, not a user credential; the ONLY thing it grants is passing the ALB
        # listener rule (reaching the app over HTTP), and the data itself stays gated behind the
        # Cognito session + CSRF/Origin checks. Its blast radius is "bypass the origin-SG hardening",
        # which is exactly the Medium gap we're closing — not data access.
        origin_secret: str | None = None
        distribution: cloudfront.Distribution | None = None
        auth_env: dict[str, str] = {}
        auth_secrets: dict[str, ecs.Secret] = {}

        if auth_enabled:
            origin_secret = self.node.try_get_context("originSecret") or None
            if not origin_secret:
                # Fail loud rather than rotating a nondeterministic secret on every synth/deploy.
                raise ValueError(
                    "Auth mode requires an origin-verify secret: pass -c originSecret=<value> "
                    "(the ALB trusts only OUR CloudFront via this header). deploy.sh generates one "
                    "if unset, but a STABLE instance must pin it (e.g. ORIGIN_SECRET=…) so "
                    "re-deploys don't rotate it. See the README in this folder.")
            # CloudFront in front of the ALB gives the app a real HTTPS origin for free (default
            # *.cloudfront.net cert) — required so the backend's __Host- session cookie (Secure) is
            # accepted by the browser. The CF→ALB leg is plain HTTP (HTTP_ONLY) inside AWS; the
            # browser→CF leg is HTTPS. This is a dynamic auth app: nothing is cacheable and every
            # cookie/auth header/query must reach the origin, so CachingDisabled + the managed
            # AllViewerExceptHostHeader origin-request policy (forwards all viewer headers EXCEPT
            # Host — sending the browser Host would break ALB host-based routing / the CF cert).
            origin = cloudfront_origins.LoadBalancerV2Origin(
                alb,
                protocol_policy=cloudfront.OriginProtocolPolicy.HTTP_ONLY,
                http_port=80,
                # Origin-bypass defense: every request from OUR CloudFront carries this secret
                # header; the ALB listener (below) forwards ONLY when it matches, 403s otherwise.
                custom_headers={"X-Origin-Verify": origin_secret},
            )
            dist_kwargs: dict = dict(
                default_behavior=cloudfront.BehaviorOptions(
                    origin=origin,
                    viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                    allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,  # login POSTs the callback
                    cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,
                    origin_request_policy=(
                        cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER),
                ),
                comment="stoa multi-user auth mode (HTTPS in front of the ALB)",
            )
            if has_custom_domain:
                dist_kwargs["domain_names"] = [custom_domain]
                dist_kwargs["certificate"] = acm.Certificate.from_certificate_arn(
                    self, "StoaCert", custom_cert_arn)
            distribution = cloudfront.Distribution(self, "StoaCdn", **dist_kwargs)

            # Public origin = the custom domain if supplied, else the CloudFront domain token.
            public_host = custom_domain if has_custom_domain else distribution.distribution_domain_name
            public_origin = f"https://{public_host}"
            redirect_url = f"{public_origin}/api/auth/callback"  # matches backend /api/auth/callback

            user_pool = cognito.UserPool(
                self, "StoaUserPool",
                self_sign_up_enabled=False,          # invite-only; first login becomes owner (app-side)
                sign_in_aliases=cognito.SignInAliases(email=True),
                # Explicit password policy (>= Cognito defaults, tightenable later): 12+ chars,
                # lower+upper+digits required, symbols optional (reasonable for a team instance).
                password_policy=cognito.PasswordPolicy(
                    min_length=12,
                    require_lowercase=True,
                    require_uppercase=True,
                    require_digits=True,
                    require_symbols=False,
                ),
                # Optional TOTP MFA (no SMS — avoids per-message cost and SIM-swap risk). Users
                # can opt in; can be raised to REQUIRED for a hardened/shared instance later.
                mfa=cognito.Mfa.OPTIONAL,
                mfa_second_factor=cognito.MfaSecondFactor(sms=False, otp=True),
                # RETAIN: this is a persistent multi-user instance — the user pool
                # holds the accounts you invite, so it must survive a stack replace/`cdk destroy` (the same
                # "never tear down data it hosts" rule that keeps Aurora on SNAPSHOT + S3 on RETAIN).
                removal_policy=cdk.RemovalPolicy.RETAIN,
            )
            # A stable hosted domain backs the OIDC issuer; derive it from account+region so a
            # fresh deploy gets a deterministic, collision-resistant prefix. This SAME prefix builds
            # the RP-initiated-logout URL below (STOA_AUTH_OIDC_LOGOUT_URL) — one variable, so the
            # hosted domain and the logout URL provably can't drift.
            cognito_domain_prefix = f"stoa-{self.account}-{self.region}"
            user_pool.add_domain(
                "StoaUserPoolDomain",
                cognito_domain=cognito.CognitoDomainOptions(domain_prefix=cognito_domain_prefix),
            )
            client = user_pool.add_client(
                "StoaUserPoolClient",
                generate_secret=True,
                o_auth=cognito.OAuthSettings(
                    flows=cognito.OAuthFlows(authorization_code_grant=True),
                    scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL,
                            cognito.OAuthScope.PROFILE],
                    # Register the SAME URL the app uses for the OIDC redirect. Cognito rejects a
                    # callback that isn't in this list, so this closes the chicken-and-egg: CDK
                    # resolves the CF domain token and feeds it to BOTH the client and the container.
                    callback_urls=[redirect_url],
                    logout_urls=[public_origin + "/"],
                ),
                supported_identity_providers=[
                    cognito.UserPoolClientIdentityProvider.COGNITO],
            )
            issuer = (f"https://cognito-idp.{self.region}.amazonaws.com/"
                      f"{user_pool.user_pool_id}")
            # A signing secret for the browser session cookie (backend's validate_auth_config
            # requires STOA_AUTH_SESSION_SECRET whenever auth != none). 64 chars for margin over the
            # 32-char default; exclude_punctuation so the cookie-signing key has no shell/encoding
            # surprises when it flows through env → the signer.
            session_secret = secretsmanager.Secret(
                self, "StoaAuthSessionSecret",
                generate_secret_string=secretsmanager.SecretStringGenerator(
                    password_length=64, exclude_punctuation=True),
            )

            # Plumb the Cognito client secret to STOA_AUTH_OIDC_CLIENT_SECRET (a boot-blocking gap
            # if omitted — the app can't complete the OIDC exchange without it).
            # ECS container secrets must come from a Secrets Manager secret / SSM param, but the
            # client secret is a SecretValue, not a secretsmanager.Secret. In this CDK version,
            # `client.user_pool_client_secret` transparently provisions a
            # Custom::DescribeCognitoUserPoolClient resource that reads UserPoolClient.ClientSecret
            # at deploy time and resolves to an Fn::GetAtt token — so we simply populate a
            # secretsmanager.Secret with that SecretValue (no plaintext ever lands in the template;
            # the SecretString is the GetAtt reference, resolved by CloudFormation at deploy). The
            # task then consumes it via ecs.Secret.from_secrets_manager below.
            client_secret = secretsmanager.Secret(
                self, "StoaAuthClientSecret",
                secret_string_value=client.user_pool_client_secret,
            )
            auth_env = {
                # issuer + client_id + redirect_url are public identifiers, not secrets → plain env.
                "STOA_AUTH_MODE": "oidc",
                "STOA_AUTH_OIDC_ISSUER": issuer,
                "STOA_AUTH_OIDC_CLIENT_ID": client.user_pool_client_id,
                "STOA_AUTH_OIDC_REDIRECT_URL": redirect_url,
                # The CSRF Origin check needs the BROWSER-facing origin, not the internal ALB origin
                # it sees behind CloudFront (AllViewerExceptHostHeader strips Host; the CF->ALB leg is
                # plain HTTP). Feed it the public origin from config — the backend derives it from
                # STOA_AUTH_OIDC_REDIRECT_URL if unset, but we set it explicitly so the two can't drift.
                "STOA_AUTH_PUBLIC_ORIGIN": public_origin,
                # RP-initiated logout: Cognito omits the standard OIDC end_session_endpoint, so the app
                # needs its hosted-UI /logout URL to end the IdP session (else logout silently re-auths).
                # Built from the SAME `cognito_domain_prefix` variable as user_pool.add_domain above, so
                # the hosted domain and this logout URL share one source and provably can't drift.
                "STOA_AUTH_OIDC_LOGOUT_URL":
                    f"https://{cognito_domain_prefix}.auth.{self.region}.amazoncognito.com/logout",
                # MCP transport DNS-rebinding Host allowlist. The MCP SDK defaults to a LOCALHOST-ONLY
                # allowlist and 421s any non-localhost Host — but behind CloudFront->ALB the app can't
                # predict the exact forwarded Host, so we set "*" (allow any Host). This is safe here
                # because the /mcp endpoint is ALREADY gated by three layers in front of it:
                # CloudFront's X-Origin-Verify secret + the ALB security group (CloudFront prefix-list
                # only) + PAT bearer auth. Those are the real access control; the SDK's Host check is
                # redundant defense-in-depth, so allowing any Host avoids brittle host-string matching
                # against whatever CloudFront/ALB forwards while losing no real protection. (To be
                # precise instead, one could set the public host + "*.elb.amazonaws.com:*".)
                "STOA_MCP_ALLOWED_HOSTS": "*",
                # Enable stoa's OWN OAuth 2.1 authorization server in multi-user auth mode so MCP
                # clients (Claude.ai/ChatGPT/Cursor) self-onboard via DCR + in-app consent + rotating
                # scoped tokens — no hand-minted PAT. Only set on the auth=true path (the AS boot guard
                # requires a non-none auth mode AND https; both hold here — STOA_AUTH_PUBLIC_ORIGIN is the
                # CloudFront https origin above). Off everywhere else (default false) → MCP auth stays
                # PAT-only. This makes the advertised authorization_servers metadata truthful.
                "STOA_OAUTH_AS_ENABLED": "true",
            }
            auth_secrets = {
                "STOA_AUTH_SESSION_SECRET": ecs.Secret.from_secrets_manager(session_secret),
                "STOA_AUTH_OIDC_CLIENT_SECRET": ecs.Secret.from_secrets_manager(client_secret),
            }

        # --- Ingress boundary ---
        # Auth mode: your users reach the app through the HTTPS CloudFront URL; the ALB accepts
        # traffic ONLY from CloudFront's edge (the AWS-managed origin-facing prefix list), never
        # a single IP and never 0.0.0.0/0. So auth (the login), not an IP allowlist, is the access
        # control — `allowedIp` is no longer required when auth=true.
        # Single-user mode (default): the ALB is locked to one /32, exactly as before.
        allowed_ip = self.node.try_get_context("allowedIp")
        if auth_enabled:
            # AWS-managed prefix list of CloudFront's globally-distributed origin-facing servers.
            # fromLookup resolves the real pl-id at deploy (a synth-time placeholder offline), so
            # the ALB is reachable only via CloudFront — direct public hits to the ALB are blocked.
            cf_origin_facing = ec2.PrefixList.from_lookup(
                self, "CloudFrontOriginFacing",
                prefix_list_name="com.amazonaws.global.cloudfront.origin-facing")
            alb_sg.add_ingress_rule(
                ec2.Peer.prefix_list(cf_origin_facing.prefix_list_id), ec2.Port.tcp(80),
                "CloudFront edge only (multi-user auth mode via HTTPS CDN)")
        else:
            if not allowed_ip:
                # Fail loud rather than silently deploying an open ALB.
                raise ValueError(
                    "Set -c allowedIp=<your.ip>/32 (single-user lock), "
                    "or -c auth=true for CloudFront-gated multi-user auth mode. "
                    "See the README in this folder.")
            alb_sg.add_ingress_rule(
                ec2.Peer.ipv4(allowed_ip), ec2.Port.tcp(80), "single-user HTTP")

        task.add_container(
            "app",
            image=image,
            logging=ecs.LogDriver.aws_logs(
                stream_prefix="stoa",
                log_retention=logs.RetentionDays.ONE_WEEK,
            ),
            environment={
                "STOA_AWS_REGION": DEFAULT_REGION,
                "STOA_STORAGE_PROVIDER": "s3",
                "STOA_LLM_PROVIDER": "bedrock",
                "STOA_BEDROCK_MODEL_ID": "us.anthropic.claude-opus-4-8",
                "STOA_S3_BUCKET": bucket.bucket_name,
                "STOA_DB_NAME": "stoa",
                **auth_env,  # empty unless -c auth=true
            },
            secrets={
                "STOA_DB_HOST": ecs.Secret.from_secrets_manager(db.secret, "host"),
                "STOA_DB_PORT": ecs.Secret.from_secrets_manager(db.secret, "port"),
                "STOA_DB_USER": ecs.Secret.from_secrets_manager(db.secret, "username"),
                "STOA_DB_PASSWORD": ecs.Secret.from_secrets_manager(db.secret, "password"),
                **auth_secrets,  # empty unless -c auth=true
            },
            port_mappings=[ecs.PortMapping(container_port=8000)],
        )

        service = ecs.FargateService(
            self, "StoaService",
            cluster=cluster,
            task_definition=task,
            desired_count=1,
            security_groups=[svc_sg],
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
            # The app builds the Bedrock client eagerly at FastAPI startup (lifespan
            # recovery-sweep), so the container needs startup grace before the first
            # ALB health check — otherwise ECS reaps the task mid-boot and never stabilizes.
            health_check_grace_period=cdk.Duration.seconds(120),
        )
        # Aurora ingress from the service only (closes the "nothing can reach the DB" gap).
        db.connections.allow_default_port_from(service, "Fargate service to Aurora")

        health_check = elbv2.HealthCheck(
            path="/api/health",
            healthy_http_codes="200",
            # Lenient interval/thresholds to ride out the eager-boot window.
            interval=cdk.Duration.seconds(30),
            timeout=cdk.Duration.seconds(10),
            healthy_threshold_count=2,
            unhealthy_threshold_count=5,
        )
        if auth_enabled:
            # Origin-bypass fix: the listener DEFAULT action is a fixed 403 — anything hitting the
            # ALB directly (or via an attacker's CloudFront) without our secret header is refused.
            # A higher-priority rule forwards to the app ONLY when X-Origin-Verify matches the
            # value OUR CloudFront injects. So the app is reachable exclusively through our CDN.
            target_group = elbv2.ApplicationTargetGroup(
                self, "EcsTarget",
                vpc=vpc,
                port=8000,
                protocol=elbv2.ApplicationProtocol.HTTP,
                targets=[service],
                health_check=health_check,
            )
            listener.add_action(
                "DefaultDeny",
                action=elbv2.ListenerAction.fixed_response(
                    403, content_type="text/plain",
                    message_body="Forbidden: reach this app via its HTTPS URL."),
            )
            listener.add_action(
                "OnlyOurCloudFront",
                priority=10,
                conditions=[
                    elbv2.ListenerCondition.http_header("X-Origin-Verify", [origin_secret]),
                ],
                action=elbv2.ListenerAction.forward([target_group]),
            )
        else:
            # Single-user mode: no CloudFront, no header — the /32 SG lock is the boundary, so the
            # target group is simply the listener's default action (unchanged behavior).
            listener.add_targets(
                "EcsTarget",
                port=8000,
                targets=[service],
                health_check=health_check,
            )
        # ALB -> service ingress on the container port.
        svc_sg.add_ingress_rule(alb_sg, ec2.Port.tcp(8000), "ALB to Fargate")

        cdk.CfnOutput(self, "BucketName", value=bucket.bucket_name)
        cdk.CfnOutput(self, "DbSecretArn", value=db.secret.secret_arn)
        cdk.CfnOutput(self, "DbEndpoint", value=db.cluster_endpoint.hostname)
        cdk.CfnOutput(self, "AlbUrl", value=f"http://{alb.load_balancer_dns_name}")
        if auth_enabled and distribution is not None:
            # The CloudFront URL is what you share with your users (the ALB isn't public).
            share_host = custom_domain if has_custom_domain else distribution.distribution_domain_name
            cdk.CfnOutput(self, "AppUrl", value=f"https://{share_host}",
                          description="The URL to share with your users — the public HTTPS entry point.")
            cdk.CfnOutput(self, "CloudFrontDomain", value=distribution.distribution_domain_name)
            cdk.CfnOutput(self, "UserPoolId", value=user_pool.user_pool_id)
            cdk.CfnOutput(
                self, "HostedLoginUrl",
                value=(f"https://stoa-{self.account}-{self.region}.auth.{self.region}"
                       f".amazoncognito.com/login?client_id={client.user_pool_client_id}"
                       f"&response_type=code&scope=openid+email+profile"
                       f"&redirect_uri={redirect_url}"),
                description="Cognito Hosted UI login URL (invite users in the User Pool first).")
