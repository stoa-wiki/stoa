"""AWS-lite tier — a cheap single-box self-host shape (`-c tier=lite`).

**Why this exists (and why it is a SEPARATE stack, not a downscaled StoaStack).** For one person
who "just wants their brain in the cloud cheaply," the production stack's Fargate + ALB + NAT is
~$48/mo of *flat* infra before any work. Lite is the "I just want my box" model: ONE small EC2
running the exact same container image (via Docker + Caddy for auto-HTTPS), a managed RDS so the
user never touches Postgres ops, the brain bundle in S3 so a box rebuild loses nothing — and **no
load balancer, no NAT**. The public-subnet box egresses to Bedrock/ECR/Let's-Encrypt through the
free Internet Gateway. That is the vanished flat infra that takes it from ~$65 → ~$25-30/mo.

Keeping it a distinct stack (StoaLiteStack) rather than a `tier` branch inside StoaStack is
deliberate: StoaStack is the production Fargate+Aurora stack (data-preserving: Aurora=SNAPSHOT /
S3=RETAIN / Cognito=RETAIN) — it must stay byte-identical so a re-deploy never perturbs it.
Additive, not a rewrite.

**Sizing rationale.** The identical image runs in PRODUCTION today in a 1 GB / 0.5 vCPU single-
process Fargate task (single uvicorn, no `--workers`) — so ~1 GB is the measured ceiling for the
whole app (FastAPI + in-process job runner + static serving). On lite the two big memory consumers
are OFF the box by design (LLM/embedder = remote Bedrock/BYO; Postgres = RDS), so a 2 GB `t4g.small`
carries ~1 GB headroom. The ingest pipeline is I/O-and-API-bound (its LLM calls are `await`s on
remote APIs), and the in-process runner serializes jobs → a burstable 2-vCPU Graviton box is the
cost-optimal match, not a compromise.

**Security posture (mirrors the prod least-privilege discipline).** Instance role: Bedrock
invoke-only across all models (the console model-access is the real boundary), S3 get/put/delete on
the object ARN only, DB-secret read, SSM core (keyless management — NO SSH). Only 80+443 open to the
world (Caddy + Let's-Encrypt HTTP-01); RDS reachable only from the box's SG; RDS not publicly
accessible, encrypted, single-AZ.
"""
import aws_cdk as cdk
from aws_cdk import (
    aws_ec2 as ec2,
    aws_ecr_assets as ecr_assets,
    aws_iam as iam,
    aws_rds as rds,
    aws_s3 as s3,
)
from constructs import Construct

DEFAULT_REGION = "us-west-2"  # Bedrock (Opus 4.8 + Titan v2) lives here


class StoaLiteStack(cdk.Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        arch = self.node.try_get_context("arch") or "arm64"
        # Custom domain (optional). Unset → the box uses <eip>.sslip.io, which resolves to the EIP
        # with zero DNS setup, so Caddy still gets a REAL Let's-Encrypt cert on first boot. A real
        # domain drops in with -c domain=stoa.example.com (point its A-record at the ElasticIp
        # output first, since Let's-Encrypt HTTP-01 needs the name to resolve to the box).
        custom_domain = self.node.try_get_context("domain") or None

        # --- Network: a minimal 2-tier VPC (public for the box, isolated for RDS). NO NAT. --------
        # The box lives in a PUBLIC subnet (gets a public IP + the EIP) and egresses to
        # Bedrock/ECR/Let's-Encrypt through the free Internet Gateway — so there is deliberately no
        # NAT gateway (the ~$32/mo line that makes production "flat infra"). RDS sits in an ISOLATED
        # subnet (no egress route) reachable only from the box's security group.
        vpc = ec2.Vpc(
            self, "LiteVpc",
            max_azs=2,  # RDS requires a subnet group spanning >= 2 AZs even for a single-AZ instance
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="Public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24),
                ec2.SubnetConfiguration(
                    name="Isolated", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24),
            ],
        )

        # --- S3: the brain bundle, DETERMINISTICALLY named so a box rebuild reattaches it ---------
        # stoa-lite-{account}-{region}: predictable (no random suffix to rediscover after a rebuild)
        # and distinct from the prod bucket (stoa-{account}-{region} would collide). RETAIN so a
        # `cdk destroy` of the box never deletes the user's brain (retaining it is the whole point).
        bucket = s3.Bucket(
            self, "LiteBucket",
            bucket_name=f"stoa-lite-{self.account}-{self.region}",
            versioned=True,
            removal_policy=cdk.RemovalPolicy.RETAIN,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
        )

        # --- RDS: managed db.t4g.micro Postgres 16 (pgvector), single-AZ, isolated ----------------
        db_sg = ec2.SecurityGroup(self, "LiteDbSg", vpc=vpc, allow_all_outbound=False,
                                  description="stoa-lite RDS - box SG only")
        db = rds.DatabaseInstance(
            self, "LiteDb",
            engine=rds.DatabaseInstanceEngine.postgres(
                # pgvector is available on RDS Postgres 16 (CREATE EXTENSION vector, migration 0001).
                # Pin a supported 16.x minor (same version-pinning discipline as prod Aurora). 16.9 is the
                # earliest minor RDS still lets you CREATE in us-west-2 (16.8 and below reached
                # end-of-standard-support and are create-blocked — verified via
                # `aws rds describe-db-engine-versions`); auto_minor_version_upgrade rolls it forward.
                version=rds.PostgresEngineVersion.VER_16_9,
            ),
            instance_type=ec2.InstanceType.of(
                ec2.InstanceClass.BURSTABLE4_GRAVITON, ec2.InstanceSize.MICRO),
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            security_groups=[db_sg],
            multi_az=False,                 # single-AZ — lite is not HA (production is)
            allocated_storage=20,           # 20 GB gp is plenty for a personal brain's rows
            max_allocated_storage=100,      # storage autoscaling headroom, no manual resize
            storage_encrypted=True,
            database_name="stoa",
            credentials=rds.Credentials.from_generated_secret("stoa"),
            backup_retention=cdk.Duration.days(7),
            auto_minor_version_upgrade=True,
            publicly_accessible=False,
            removal_policy=cdk.RemovalPolicy.SNAPSHOT,  # final snapshot on destroy — never silent loss
        )

        # --- The box's IAM role: least-privilege, mirrors the prod task role ----------------------
        role = iam.Role(
            self, "LiteInstanceRole",
            assumed_by=iam.ServicePrincipal("ec2.amazonaws.com"),
            managed_policies=[
                # SSM Session Manager: the operator reaches the box with NO SSH port + NO key pair.
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "AmazonSSMManagedInstanceCore"),
            ],
        )
        # S3: exactly the ops the storage provider uses (get/put/delete on the object ARN) — no
        # List*, no object-lock, no s3:* (same least-privilege posture as the prod task role).
        role.attach_inline_policy(iam.Policy(
            self, "LiteS3Access",
            statements=[iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                resources=[bucket.arn_for_objects("*")],
            )],
        ))
        # Bedrock: INVOKE-ONLY across all foundation-models + inference-profiles (the console
        # model-access is the real boundary; switching per-stage models never needs an infra change).
        role.attach_inline_policy(iam.Policy(
            self, "LiteBedrockInvoke",
            statements=[iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                resources=[
                    "arn:aws:bedrock:*::foundation-model/*",
                    f"arn:aws:bedrock:*:{self.account}:inference-profile/*",
                ],
            )],
        ))
        db.secret.grant_read(role)

        # --- The container image (same image as prod), built on deploy and pushed to ECR ----------
        asset_platform = (
            ecr_assets.Platform.LINUX_ARM64 if arch == "arm64" else ecr_assets.Platform.LINUX_AMD64)
        image = ecr_assets.DockerImageAsset(
            self, "LiteImage",
            directory="../..",              # oss/ root (deploy/aws/ is two levels down)
            file="backend/Dockerfile",
            platform=asset_platform,
        )
        image.repository.grant_pull(role)   # the box pulls the image from ECR via the instance role

        # --- The box's security group: ONLY 80 + 443 to the world (Caddy + Let's-Encrypt) --------
        box_sg = ec2.SecurityGroup(self, "LiteBoxSg", vpc=vpc, allow_all_outbound=True,
                                   description="stoa-lite box - 80/443 only, no SSH")
        # NOTE: AWS SG rule descriptions accept only a-zA-Z0-9. _-:/()#,@[]+=&;{}!$* — NO apostrophe
        # (a real-deploy-only constraint the production deploy hit as the "non-ASCII SG description" bug;
        # unit tests + cfn-lint are blind to it, so test_lite_sg_descriptions_are_aws_valid guards it).
        box_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(80),
                                "HTTP (ACME HTTP-01 challenge + redirect to HTTPS)")
        box_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(443),
                                "HTTPS (Caddy-terminated app traffic)")
        # RDS admits Postgres ONLY from the box SG (never the internet).
        db_sg.add_ingress_rule(box_sg, ec2.Port.tcp(5432), "stoa box to RDS Postgres")

        # --- The Elastic IP (survives a box rebuild so DNS + the Caddy cert never break) ----------
        eip = ec2.CfnEIP(self, "LiteEip", domain="vpc",
                         tags=[cdk.CfnTag(key="Name", value="stoa-lite")])

        cpu_type = (ec2.AmazonLinuxCpuType.ARM_64 if arch == "arm64"
                    else ec2.AmazonLinuxCpuType.X86_64)
        machine_image = ec2.MachineImage.latest_amazon_linux2023(cpu_type=cpu_type)

        # UserData: install docker + compose plugin, log in to ECR, write the compose + Caddyfile,
        # fetch the DB secret, derive the DOMAIN, and boot the stack. Kept as a here-doc so the box
        # runs the SAME image + the SAME auto-HTTPS Caddy as the provider-agnostic deploy/lite recipe.
        # DOMAIN default = <eip>.sslip.io, built from the ALLOCATED Elastic IP (eip.ref, a synth-time
        # CloudFormation token — the real IP), NOT a runtime `checkip` call. That avoids the race
        # where the box would read its ephemeral public IP before the EIP association lands, and
        # sslip.io resolves <ip>.sslip.io → that IP so Let's-Encrypt HTTP-01 succeeds with zero DNS.
        domain_expr = custom_domain or f"{eip.ref}.sslip.io"
        user_data = ec2.UserData.for_linux()
        user_data.add_commands(
            "set -euxo pipefail",
            "dnf update -y || yum update -y || true",
            "dnf install -y docker jq || yum install -y docker jq",
            "systemctl enable --now docker",
            # docker compose v2 plugin
            "mkdir -p /usr/local/lib/docker/cli-plugins",
            "ARCH=$(uname -m); case $ARCH in aarch64) CA=aarch64;; x86_64) CA=x86_64;; *) CA=$ARCH;; esac",
            "curl -fsSL "
            "\"https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${CA}\" "
            "-o /usr/local/lib/docker/cli-plugins/docker-compose",
            "chmod +x /usr/local/lib/docker/cli-plugins/docker-compose",
            # region + account for ECR login + secret fetch
            f'REGION="{self.region}"',
            'TOKEN=$(curl -fsS -X PUT "http://169.254.169.254/latest/api/token" '
            '-H "X-aws-ec2-metadata-token-ttl-seconds: 300")',
            'ACCOUNT=$(curl -fsS -H "X-aws-ec2-metadata-token: $TOKEN" '
            '"http://169.254.169.254/latest/dynamic/instance-identity/document" | jq -r .accountId)',
            'aws ecr get-login-password --region "$REGION" | docker login --username AWS '
            '--password-stdin "${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com"',
            f'IMAGE="{image.image_uri}"',
            'docker pull "$IMAGE"',
            # DB creds from Secrets Manager (never baked into the template/box in plaintext).
            f'SECRET_ARN="{db.secret.secret_arn}"',
            'SECRET=$(aws secretsmanager get-secret-value --region "$REGION" '
            '--secret-id "$SECRET_ARN" --query SecretString --output text)',
            'export STOA_DB_HOST=$(echo "$SECRET" | jq -r .host)',
            'export STOA_DB_PORT=$(echo "$SECRET" | jq -r .port)',
            'export STOA_DB_USER=$(echo "$SECRET" | jq -r .username)',
            'export STOA_DB_PASSWORD=$(echo "$SECRET" | jq -r .password)',
            'export STOA_DB_NAME=stoa',
            # DOMAIN for Caddy auto-HTTPS (custom domain, else <eip>.sslip.io — real cert either way).
            f'export DOMAIN="{domain_expr}"',
            'echo "stoa-lite booting on https://${DOMAIN}"',
            "mkdir -p /opt/stoa && cd /opt/stoa",
            # Caddyfile: reverse-proxy DOMAIN → the app; Caddy fetches + renews a Let's-Encrypt cert.
            "cat > Caddyfile <<'CADDY'",
            "{$DOMAIN} {",
            "\treverse_proxy stoa:8000",
            "}",
            "CADDY",
            # compose: the app image + a pinned Caddy; Caddy's /data (cert store) is persisted.
            "cat > docker-compose.yml <<COMPOSE",
            "services:",
            "  stoa:",
            "    image: ${IMAGE}",
            "    restart: unless-stopped",
            "    environment:",
            "      STOA_STORAGE_PROVIDER: s3",
            f"      STOA_S3_BUCKET: {bucket.bucket_name}",
            "      STOA_LLM_PROVIDER: bedrock",
            f"      STOA_AWS_REGION: {DEFAULT_REGION}",
            "      STOA_BEDROCK_MODEL_ID: us.anthropic.claude-opus-4-8",
            "      STOA_DB_HOST: ${STOA_DB_HOST}",
            "      STOA_DB_PORT: ${STOA_DB_PORT}",
            "      STOA_DB_USER: ${STOA_DB_USER}",
            "      STOA_DB_PASSWORD: ${STOA_DB_PASSWORD}",
            "      STOA_DB_NAME: ${STOA_DB_NAME}",
            "  caddy:",
            "    image: caddy:2.8",
            "    restart: unless-stopped",
            "    depends_on: [stoa]",
            "    ports: ['80:80', '443:443']",
            "    environment:",
            "      DOMAIN: ${DOMAIN}",
            "    volumes:",
            "      - ./Caddyfile:/etc/caddy/Caddyfile:ro",
            "      - caddy_data:/data",
            "      - caddy_config:/config",
            "volumes:",
            "  caddy_data:",
            "  caddy_config:",
            "COMPOSE",
            "docker compose up -d",
        )

        instance = ec2.Instance(
            self, "LiteBox",
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            instance_type=ec2.InstanceType.of(
                ec2.InstanceClass.BURSTABLE4_GRAVITON if arch == "arm64"
                else ec2.InstanceClass.BURSTABLE3, ec2.InstanceSize.SMALL),
            machine_image=machine_image,
            role=role,
            security_group=box_sg,
            user_data=user_data,
            associate_public_ip_address=True,
            block_devices=[ec2.BlockDevice(
                device_name="/dev/xvda",
                volume=ec2.BlockDeviceVolume.ebs(
                    30, volume_type=ec2.EbsDeviceVolumeType.GP3, encrypted=True),
            )],
        )
        instance.node.add_dependency(db)  # the box's boot fetches the DB secret + connects

        # Bind the Elastic IP to the box.
        ec2.CfnEIPAssociation(
            self, "LiteEipAssoc",
            allocation_id=eip.attr_allocation_id,
            instance_id=instance.instance_id,
        )

        app_host = custom_domain or f"{eip.ref}.sslip.io"
        cdk.CfnOutput(self, "ElasticIp", value=eip.ref,
                      description="Point your domain's A-record here (or use the sslip.io AppUrl).")
        cdk.CfnOutput(self, "AppUrl", value=f"https://{app_host}",
                      description="Open this once the box has booted + Caddy has a cert (~2-3 min).")
        cdk.CfnOutput(self, "BucketName", value=bucket.bucket_name)
        cdk.CfnOutput(self, "DbEndpoint", value=db.db_instance_endpoint_address)
        cdk.CfnOutput(self, "InstanceId", value=instance.instance_id,
                      description="Reach the box with: aws ssm start-session --target <id>")
