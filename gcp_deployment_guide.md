# Google Cloud Deployment Guide for AlphaBridge

## Is the project ready for hosting?

**Yes, the project is fully ready for hosting.** 

Here is why:
1. **Clear Execution Modes**: Your `main.py` is perfectly structured for background processing via the CLI (`--mode daily` and `--mode weekly`).
2. **Configuration**: API keys and settings are decoupled into an `.env` file, adhering to security best practices.
3. **Dependency Management**: Standard `requirements.txt` is already present.

### Architecture Considerations
The project relies heavily on **local state**:
- `alphabridge.db` (SQLite Database)
- `alphabridge_tg.session` (Telegram Session file)
- `logs/` directory

Because of this, you **cannot** easily use stateless "Serverless" options like Google Cloud Run or Cloud Functions without losing your database and session data between executions. 

**The Solution:** Google Cloud's **Always Free Compute Engine (e2-micro VM)**. It gives you a persistent Linux server with a 30GB disk for free, which fits this architecture perfectly.

---

## Step-by-Step Guide: Hosting on Google Cloud for Free

### Step 1: Create the Free Google Cloud VM
1. Go to the [Google Cloud Console](https://console.cloud.google.com/) and create a new project.
2. Ensure billing is enabled (required for the free tier, but you won't be charged if you strictly follow the settings below).
3. Navigate to **Compute Engine > VM Instances** and click **Create Instance**.
4. Apply these **crucial Free Tier settings**:
   - **Region**: Must be one of `us-central1` (Iowa), `us-east1` (South Carolina), or `us-west1` (Oregon).
   - **Machine Type**: Select `e2-micro` (under the General-purpose, E2 series).
   - **Boot Disk**: Click "Change". Set the OS to **Ubuntu 22.04 LTS** or **Ubuntu 24.04 LTS**. Set the Disk Type to **Standard Persistent Disk** (Do not use SSD or Balanced disk). Change the size to **30 GB**.
5. Click **Create**.

### Step 2: Access the VM and Install Dependencies
1. Once the VM status turns green, click the **SSH** button next to it in the Google Cloud Console. This will open a browser-based terminal.
2. Run the following commands to update the system and install required tools:
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install python3-pip python3-venv git sqlite3 -y
```

### Step 3: Clone the Project and Set Up
1. Clone your repository (you will need to push your local code to a private GitHub/GitLab repo first):
```bash
git clone <your-repo-url>
cd AlphaBridge
```
2. Create an isolated Python virtual environment and activate it:
```bash
python3 -m venv venv
source venv/bin/activate
```
3. Install the project dependencies:
```bash
pip install -r requirements.txt
```

### Step 4: Configure the Environment Variables
1. Create your `.env` file from the example template:
```bash
cp .env.example .env
nano .env
```
2. Paste your API keys (Gemini, Telegram, etc.) into the file. Save and exit (`Ctrl+O`, `Enter`, `Ctrl+X`).
3. **Important**: You must run the script manually once to authenticate Telegram. If this is your first time logging in from the server, Telegram will ask for a verification code.
```bash
python main.py --dry-run
```
*(Enter the code Telegram sends you to generate the persistent `alphabridge_tg.session` file).*

### Step 5: Setup Cron Jobs (Daily & Weekly)
We will use Linux `cron` to schedule your pipeline automatically.

1. Get the absolute path to your project directory:
```bash
pwd
```
*(Let's assume it outputs `/home/yourusername/AlphaBridge`)*

2. Open the crontab editor:
```bash
crontab -e
```
*(If asked to choose an editor, select `nano`)*

3. Add the following lines to schedule your jobs. **Replace `yourusername`** with the actual username from step 1.

```bash
# Run daily ingestion & evaluation at 2:00 AM UTC every day
0 2 * * * cd /home/yourusername/AlphaBridge && /home/yourusername/AlphaBridge/venv/bin/python main.py --mode daily >> /home/yourusername/AlphaBridge/logs/cron_daily.log 2>&1

# Run weekly delivery on Sundays at 8:00 AM UTC
0 8 * * 0 cd /home/yourusername/AlphaBridge && /home/yourusername/AlphaBridge/venv/bin/python main.py --mode weekly >> /home/yourusername/AlphaBridge/logs/cron_weekly.log 2>&1
```
*(Tip: The time is in UTC. You can change the `2` and `8` to run at different hours if you prefer).*

4. Save and exit (`Ctrl+O`, `Enter`, `Ctrl+X`). Your cron jobs are now active and will run entirely hands-off!
