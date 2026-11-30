# Deploy the Clipsurge community server on AWS

Cost: about $5 to $10 a month on one small machine. Your AWS Activate credits cover that for a long time.

## 1. Create the machine (about 10 minutes)
1. AWS Console, **Lightsail**, Create instance: Linux, **Ubuntu 24.04**, the **$5 or $7** plan.
2. Networking tab: open ports **80** and **443**. Close everything else except SSH (22). Restrict SSH to your own IP.
3. Attach a **static IP**.
4. Point a DNS name at that IP, for example `community.yourdomain.com` (an A record).

## 2. Install and start
```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2 git
git clone <your private repo> clipsurge && cd clipsurge
cp deploy/.env.example deploy/.env      # edit: DOMAIN and a long random COMMUNITY_ADMIN
sudo docker compose --env-file deploy/.env -f deploy/docker-compose.yml up -d --build
```
Caddy gets the HTTPS certificate by itself. Check: `https://community.yourdomain.com/healthz` returns `{"ok":true}`.

## 3. Get the public key
```bash
sudo docker compose -f deploy/docker-compose.yml logs community | grep "Public key"
```
Users paste this key and the server address into Clipsurge, Settings, Learning and community. It lets their app verify the model is genuine.

## 4. Training
The server retrains every hour once it has 300 records from 5 different people. Force it:
```bash
curl -X POST https://community.yourdomain.com/v1/train -H "x-admin: YOUR_ADMIN_KEY"
```

## 5. Protect it
- **Back up** the Docker volume `community-data`. It holds the database and the signing key.
- **Signing key:** anyone who gets `signing.key` can publish a fake model. Do not commit it. Better: keep a copy in AWS Secrets Manager.
- **Abuse:** the server limits each IP and caps any one person to 5% of the training weight. For more protection put **CloudFront with AWS WAF** in front.
- **Cost guard:** create an AWS Budget alert at $20 a month.

## 6. Before you open it to the public
- Publish a **privacy policy** and **terms** that say exactly what is collected (numbers, a liked/disliked flag, language, mode, a random ID), how long it is kept, how to delete it (the app has a Delete my shared data button), and the data licence.
- Decide who owns the data and under what licence it is released.
- If credits run out and the server stops, apps keep working: they only use the model they last downloaded.

## Not tested
The Docker build was written without Docker on the development PC, so run the first build and check `/healthz`. The server code itself ran in tests.
