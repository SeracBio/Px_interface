# AWS VPC + Site-to-Site VPN — Deployment Instructions

Last updated: 2026-07-03

---

## What This Creates

- A VPC with a public and private subnet
- An EC2 instance (t3.micro, Amazon Linux 2023) in the private subnet — no public IP, reachable only via VPN
- VPC interface endpoints for SSM, SSMMessages, and EC2Messages (no NAT gateway needed)
- A VPC gateway endpoint for S3 (for `dnf` package installs at boot)
- A Virtual Private Gateway (VGW) and Customer Gateway (CGW) for Site-to-Site VPN
- Two IPsec/IKEv2 tunnels with AES-256 encryption
- Nginx serving the Serac Px Interface over HTTPS, with a login page and a session cookie for each site (`/login`
  for production, `/dev/login` for the dev site; the `px-login` service)
- Self-signed TLS certificate stored encrypted in SSM Parameter Store
- Remote Terraform state in S3 (encrypted, versioned) with DynamoDB locking

---

## Step 1 — Prerequisites (do once)

Install [Terraform](https://developer.hashicorp.com/terraform/install) >= 1.5.0 if not already installed.

Configure the AWS CLI for `eu-north-1`:
```bash
aws configure
```

Get your AWS account ID — you'll need it for the state bucket name:
```bash
aws sts get-caller-identity --query Account --output text
```

---

## Step 2 — Bootstrap the Remote Backend (do once)

The S3 bucket and DynamoDB table for Terraform state must exist before the main config can be initialised.

```bash
cd aws-vpn/bootstrap
```

Create `bootstrap/terraform.tfvars`:
```hcl
aws_region        = "eu-north-1"
project_name      = "vpn-project"
state_bucket_name = "vpn-project-tf-state-123456789012"  # replace with your account ID
lock_table_name   = "vpn-project-tf-lock"
```

Apply:
```bash
terraform init
terraform apply
```

Then create the backend config for the main stack (kept out of git — the bucket name embeds your account ID):
```bash
cd aws-vpn
cp backend.hcl.example backend.hcl
# edit backend.hcl: set bucket = the state_bucket_name from the bootstrap output
```

---

## Step 3 — Generate the Basic Auth Hash

Run this on your local machine. Store the *password* in 1Password; only the bcrypt hash is written to disk.

```bash
htpasswd -nB serac_user > ~/.serac_aws   # asks for the password two times; keeps it out of the shell history
chmod 600 ~/.serac_aws            # contains the auth hash — keep it private
# ~/.serac_aws now holds one line: serac_user:$2y$10$...
```

Terraform reads `~/.serac_aws` automatically at apply time — no env var needed. (If the file is ever absent, it falls back to `TF_VAR_webapp_htpasswd_hash`.)

---

## Step 4 — Deploy the Main Infrastructure

```bash
cd aws-vpn
terraform init -backend-config=backend.hcl
terraform plan
terraform apply
```

> The auth hash comes from `~/.serac_aws` (Step 3) — no env var to export.
> If you previously ran `terraform init` with the old hard-coded backend, re-run
> `terraform init -backend-config=backend.hcl -reconfigure` to pick up the new partial config.
> **Tip:** upload the interface to S3 (Step 6) *before* this apply and a fresh box will serve it at boot.

Review the plan, then type `yes` when prompted.

This creates everything: VPC, VPN connection, EC2 instance, Nginx with HTTPS, TLS certificate, VPC endpoints,
the interface S3 bucket, and the Route 53 private zone + inbound resolver for the friendly hostname.

---

## Step 5 — Configure Your VPN Device (on-premises side)

After apply completes, retrieve the tunnel details:
```bash
terraform output tunnel1_address
terraform output tunnel2_address
terraform output -raw tunnel1_preshared_key
terraform output -raw tunnel2_preshared_key
terraform output tunnel1_cgw_inside_address
terraform output tunnel1_vgw_inside_address
```

Use these to configure your on-premises VPN device. For a vendor-specific config file, go to:
**AWS Console → VPC → Site-to-Site VPN Connections → select your connection → Download Configuration**

Key tunnel parameters:

| Parameter | Value |
|---|---|
| IKE version | IKEv2 |
| Encryption | AES-256 |
| Integrity | SHA-256 |
| DH group | 14 |
| Dead peer detection | Enabled |

Configure both tunnels — AWS uses one as active, one as standby for redundancy.

---

## Step 6 — Upload the Serac Px Interface (via S3)

The instance **auto-pulls** the interface from the S3 artifacts bucket at boot into
`/var/www/webapp/Px_interface/` (production, prefix `interfaces/`) and `/var/www/webapp/dev/Px_interface/` (the
dev site, prefix `dev/interfaces/`, 2026-11-09). nginx asks for the password on the full site (on the dev site
through its login page, see Step 8). The normal path is
the publish and promote steps in the README ("Publish the interface"). The steps below are the manual path
(no SSH, no manual `cp`). Upload
**before** Step 4's apply and a fresh box serves it immediately; upload after and refresh with one command.

Render (SYNTHETIC — real data waits for M365 SSO) and upload from your workstation:
```bash
conda run -n ML python tests/make_synthetic.py --out tmp
conda run -n ML python python/Px_interface.py --config tmp/config.yaml --output_dir tmp/out
BUCKET=$(terraform -chdir=aws-vpn output -raw interface_bucket)
aws s3 sync tmp/out/interfaces/ "s3://$BUCKET/interfaces/" --region eu-north-1 --exclude "*_2dtest.html"
```

To refresh a **running** box (new render, no reboot) — pull the new files onto it via SSM:
```bash
aws ssm start-session --target "$(terraform output -raw ec2_instance_id)" --region eu-north-1
# on the box:
sudo aws s3 sync s3://<BUCKET>/interfaces/ /var/www/webapp/Px_interface/ --region eu-north-1
exit
```

---

## Step 7 — Enable the friendly hostname (advantedge.seracbio.com)

The apply creates a Route 53 **private zone** (`advantedge.seracbio.com`) + an **inbound resolver** so the
interface is reachable at a friendly, VPN-only name pointing at the EC2's fixed IP (`172.20.2.10`). Finish the
on-prem side:

1. Get the resolver endpoint IPs:
   ```bash
   terraform output resolver_inbound_ips
   ```
2. On the **FortiGate / on-prem DNS**, add a **conditional forwarder**: forward **only** `advantedge.seracbio.com`
   to those IPs. Do **not** forward all of `seracbio.com` — that would break public resolution.
3. Confirm the URL: `terraform output webapp_url` → `https://advantedge.seracbio.com/Px_interface/`.

---

## Step 8 — Test in the Browser

From any machine on the VPN, open the friendly name (once Step 7's forwarder is live):
```
https://advantedge.seracbio.com/Px_interface/
```
Or by private IP directly (works immediately, no DNS needed; cert will warn on the bare IP):
```
https://172.20.2.10/Px_interface/          # or: terraform output ec2_private_ip
```

You will see the login page — use the `serac_user` credentials from step 3. Off the VPN it is
unreachable, by design.

### The login pages (`/login`, `/dev/login`, 2026-12-09)

Each site has a login page in place of the browser's sign-in box, because 1Password fills a form in a page but
cannot fill the browser's box. The username and password do not change.

| Site | Pages | Login page | Cookie | Cookie path |
|---|---|---|---|---|
| production | `/Px_interface/` | `/login` | `px` | `/` |
| dev | `/dev/Px_interface/` | `/dev/login` | `px_dev` | `/dev/` |

- nginx sends a request for a page of a site without a valid cookie of that site to its login page
  (`?next=<page>`).
- The `px-login` service (`aws-vpn/px_login.py`, Python standard library, `127.0.0.1:8081`) shows the form. On a
  sign-in it asks nginx to check the username and password against `/etc/nginx/.htpasswd` (`127.0.0.1:8082`).
  Then it sets the cookie of the site and opens the page again, with its `#` part.
- The cookie holds a session key that the boot pass makes at each boot (`/etc/px-login/token`; nginx reads it
  from `/etc/px-login/token.map`). A server restart signs everybody out.
- A sign-in lasts `login_hours` (variable, default 12). `/logout` and `/dev/logout` sign out.
- In 1Password, add `https://advantedge.seracbio.com/login` and `https://advantedge.seracbio.com/dev/login` as
  websites of the login item.
- A path outside the two sites keeps the browser's sign-in box (`auth_basic` at the server level).

**The photo and the logo of the login page.** nginx serves them from `/login/` with no password. The boot pass
copies them from the S3 folder `login/` to `/var/www/webapp/login/`. Upload them one time, before the apply that
first needs them. From the repo root:

```bash
B=$(terraform -chdir=aws-vpn output -raw interface_bucket)
aws s3 cp images/serac_biosciences_cover.jpeg "s3://$B/login/cover.jpg" --region eu-north-1
aws s3 cp images/serac_logo_combined_rgb-1200x1081.jpg "s3://$B/login/logo.jpg" --region eu-north-1
```

If a file is missing, the page shows a light blue band in place of the photo, or the word "Serac" in place of
the logo. To change a file later, upload it again with the same name. Then copy it onto the running box with
SSM: `sudo aws s3 sync s3://<BUCKET>/login/ /var/www/webapp/login/ --region eu-north-1`. This change needs no apply.

A change to `px_login.py`, to `user_data.sh.tftpl` or to `login_hours` changes the user data, so
`terraform apply` replaces the EC2 (`user_data_replace_on_change`). Both sites stop until the new box has
provisioned (about 6 minutes on 2026-12-09; see the note below).

To check the service over SSM: `systemctl status px-login` / `journalctl -u px-login`. On the box,
`curl -sk -o /dev/null -w '%{http_code} %{redirect_url}\n' https://127.0.0.1/Px_interface/` gives
`302 https://127.0.0.1/login?next=/Px_interface/`. AL2023 runs SELinux in
permissive mode by default. In enforcing mode, SELinux can stop nginx on the ports 8081 and 8082; see the
denials with `ausearch -m AVC -ts recent`.

> **A freshly applied/replaced box self-provisions in the background** — `user_data` installs a systemd unit
> (`provision-webapp`) that waits for the network then retries `dnf`/SSM/S3 until they answer, so `nginx` may take
> a few minutes to start (no manual `part-001`/SSH needed). If the page refuses to connect right after apply,
> wait about 6 min. Before nginx starts, the boot pass copies both sites from S3 (about 1.8 GB and 48,000 files
> on 2026-12-09). This time increases when the interface gets larger. To watch progress over SSM: `systemctl status provision-webapp` / `journalctl -u provision-webapp`.

### Remove the self-signed cert browser warning (optional but recommended)

Export the certificate:
```bash
terraform output tls_cert_pem > serac-internal.crt
```

Install it on each employee machine:
- **Windows:** Double-click → Install Certificate → Local Machine → Trusted Root Certification Authorities
- **macOS:** Double-click → Keychain Access → System keychain → set to Always Trust
- **Linux:** Copy to `/usr/local/share/ca-certificates/` and run `sudo update-ca-certificates`

---

## Architecture Overview

```
On-prem / VPN                         AWS VPC (172.20.0.0/16)
(192.168.146.0/24, 10.0.14.0/24)        Private subnets (172.20.2.0/24, 172.20.3.0/24)
      |                                        |
  FortiGate  <-- IPsec/IKEv2 (2 tunnels) --> Virtual Private Gateway
      |   \                                    |
      |    `-- DNS: advantedge.seracbio.com -> Route 53 inbound resolver
      |          (conditional forwarder)       (private zone -> 172.20.2.10)
      |                                        |
      |                               EC2 t3.micro @ 172.20.2.10
      |                               nginx HTTPS + login page (session cookie)
      |                               serves /Px_interface/ + /dev/Px_interface/  (auto-pulled from S3 at boot)
      |                                        |
      |                        (SSM + S3 + DNS via VPC endpoints — no NAT, no public IP)
```

---

## Certificate Renewal

The TLS certificate is valid for 825 days (~2 years) from the date of `terraform apply`.
To renew it before expiry:
```bash
terraform apply -replace=tls_self_signed_cert.webapp
```
The EC2 instance will be reprovisioned automatically with the new cert.

Check the current expiry at any time:
```bash
terraform output tls_cert_expiry
```

---

## Tear Down

```bash
# Main infrastructure
cd aws-vpn
terraform destroy

# Bootstrap resources (only when completely done with the project)
cd aws-vpn/bootstrap
terraform destroy
```

Note: the S3 bucket and DynamoDB table have `prevent_destroy = true`. Remove those lifecycle blocks before destroying the bootstrap stack, otherwise `terraform destroy` will error.

---

## Security Notes

- EC2 has no public IP and no SSH port open — only reachable through the VPN tunnel.
- Administration is done via SSM Session Manager (no key pair required; all sessions are logged to CloudTrail).
- IMDSv2 is enforced on the EC2 instance to prevent SSRF-based metadata attacks.
- Terraform state is encrypted at rest (SSE-KMS) and in transit (TLS-only bucket policy), and versioned.
- The basic auth password hash is never stored in the repo or `terraform.tfvars` — read from `~/.serac_aws` at apply time and stored as an SSM SecureString (`/<project>/webapp/htpasswd`), which the instance fetches at boot. It is deliberately kept out of `user_data` (which is readable on-box via IMDS).
- VPN pre-shared keys are auto-generated by AWS and stored only in remote state (encrypted).
- HSTS is intentionally disabled until the TLS certificate is distributed to employee trust stores. Once it is, re-enable it in the nginx config in `ec2.tf`.
