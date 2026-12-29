# Deploying BankGuard AI on AWS EC2 (Docker Compose + CD over SSH)

The app runs on one EC2 instance with the same `docker compose` stack used locally. After a one-time setup,
a deployment is started by hand from GitHub (**Actions → cd → Run workflow**) and `.github/workflows/cd.yml`
does the rest. Pushes to `main` run CI only; they never deploy on their own.

1. SSH to the instance's public IP.
2. Clone the repository on first use, or fetch.
3. Check out the verified commit.
4. Run `scripts/deploy_ec2.sh`:
   - `docker compose up -d --build`;
   - wait until the backend is healthy and the API answers through nginx;
   - **roll back automatically** to the previously deployed commit if it is not.

Secrets stay in `.env` on the instance and never pass through GitHub.

## Before you start

- **Who can reach it.** The app has a demo identity picker, not real sign-in. Open the web ports to your
  own IP first.
- **Model.** Keep the default deterministic **mock** model. It needs no key, and nothing leaves the instance.

## 1. Launch the instance (AWS Console → EC2 → Launch instance)

| Setting | Value |
|---|---|
| AMI | Ubuntu Server 24.04 LTS (x86_64) |
| Type | `t3.medium` (2 vCPU, 4 GB). Smaller types can run out of memory building the UI |
| Storage | 30 GB gp3 |
| Key pair | Create one or choose one (for your own SSH access) |
| Security group, inbound | **22** (SSH) from anywhere (GitHub runners have changing IPs; key-only login). **80** and **443** from *My IP* to start |

Then allocate an **Elastic IP** and associate it with the instance (EC2 → Elastic IPs). The public address then
stays the same across stops and starts, and `EC2_HOST` below never changes.

Port 22 open to the internet is protected by key-only login, which is the Ubuntu AMI default. Tighter
alternatives, if needed later: AWS Systems Manager instead of SSH, or a self-hosted GitHub runner inside the
VPC.

## 2. Install Docker (on the instance)

```bash
ssh -i your-key.pem ubuntu@<ELASTIC_IP>
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit   # log in again so the docker group applies
```

## 3. First deployment by hand (on the instance)

```bash
git clone https://github.com/ArnavNayakk/bankguard-chatboat.git ~/bankguard
cd ~/bankguard
cp .env.example .env
TOKEN=$(openssl rand -base64 32 | tr -d '/+=')
sed -i "s|^BANKGUARD_ADMIN_TOKEN=.*|BANKGUARD_ADMIN_TOKEN=$TOKEN|" .env
sed -i "s|^BANKGUARD_APP_ENV=.*|BANKGUARD_APP_ENV=demo|" .env
echo "BANKGUARD_UI_PORT=80" >> .env
chmod 600 .env
echo "Admin token: $TOKEN"            # save it in your password manager
bash scripts/deploy_ec2.sh "$(git rev-parse HEAD)"   # build, start, health-check (about 5–10 min the first time)
```

Open `http://<ELASTIC_IP>`. `demo` keeps the customer picker, Evaluations and the Security Lab on;
`production` switches them off on purpose.

## 4. Set up deployment from GitHub

On your PC (PowerShell), create a **dedicated deploy key**. It is separate from your own key, so it can be
revoked on its own.

```powershell
ssh-keygen -t ed25519 -f bankguard-deploy -N '""' -C "github-actions-deploy"
ssh-keyscan -H <ELASTIC_IP>            # copy this output for EC2_KNOWN_HOSTS
```

Allow the deploy key on the instance:

```bash
echo "<contents of bankguard-deploy.pub>" >> ~/.ssh/authorized_keys
```

In GitHub, go to the repository → **Settings → Secrets and variables → Actions**.

| Secret | Value |
|---|---|
| `EC2_HOST` | the Elastic IP |
| `EC2_SSH_KEY` | the whole contents of the private file `bankguard-deploy` |
| `EC2_KNOWN_HOSTS` | the `ssh-keyscan -H` output. It pins the server identity; without it the first connection is trusted blindly |

Optional **variables**: `EC2_USER` (default `ubuntu`) and `EC2_APP_DIR` (default `bankguard`, in the home
directory).

Optional approval: **Settings → Environments → `production`**, then add yourself as a required reviewer.

Until `EC2_HOST` and `EC2_SSH_KEY` exist, the `cd` workflow skips itself with a notice instead of failing.

## 5. Using it

- **Release:** make sure `ci` is green on `main`, then Actions → `cd` → *Run workflow* (commit left empty
  deploys the latest `main`).
- **Roll back:** Actions → `cd` → *Run workflow*, and enter an earlier commit SHA.
- **On the instance:**
  - `cat ~/bankguard/.deployed-sha` shows what is live;
  - `docker compose -p bankguard logs -f backend` shows the logs;
  - `cd ~/bankguard && git fetch && bash scripts/deploy_ec2.sh <sha>` deploys by hand.
- **Data:** the SQLite database and evaluation runs live in the Docker volume `bankguard_bankguard-var`, which
  survives deployments.
- **Cost:** stop the instance when you are not demoing. The Elastic IP is billed while it is not attached to
  a running instance, so release it if you tear everything down.

## 6. Optional: HTTPS with a domain

Point a DNS A record at the Elastic IP. On the instance, set `BANKGUARD_UI_PORT=8080` in `.env`, then create
`~/bankguard/docker-compose.override.yml`. Docker Compose loads that file automatically, so CD keeps working
unchanged.

```yaml
services:
  frontend:
    ports: !reset []
  caddy:
    image: caddy:2-alpine
    ports: ["80:80", "443:443"]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy-data:/data
    depends_on: [frontend]
    restart: unless-stopped
volumes:
  caddy-data:
```

and `~/bankguard/Caddyfile`:

```text
bankguard.yourdomain.com {
    reverse_proxy frontend:8080
}
```

Then run `bash scripts/deploy_ec2.sh "$(git rev-parse HEAD)"`. Caddy obtains and renews the certificate itself.

## What was verified, and what was not

- **Verified (locally, in a Linux container playing the instance):** the exact commands `cd.yml` sends over
  SSH, against a stand-in Git remote.
  - Without `.env`, the run fails with a clear message.
  - A good commit deploys healthy and is recorded.
  - A deliberately broken commit (the backend exits at start) is detected, **rolled back** to the good
    commit, which comes back healthy, and the run exits non-zero so the GitHub job turns red.
- **Verified on AWS:** deployments from GitHub Actions to a real EC2 instance (Ubuntu 24.04), with the app
  health-checked from outside afterwards.
- **Not verified:** the optional HTTPS setup (section 6).
