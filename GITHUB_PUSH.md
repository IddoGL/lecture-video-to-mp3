# Push this project to a new GitHub repo

Your folder is already a git repo with one commit. To put it on GitHub:

## Option A: Create repo on GitHub, then push (no extra install)

1. Go to **https://github.com/new**
2. Choose a **Repository name** (e.g. `eschatology-audio` or `lecture-video-to-mp3`)
3. Leave it **empty** (no README, no .gitignore — you already have them)
4. Click **Create repository**
5. In this folder, run (replace `YOUR_USERNAME` and `REPO_NAME` with yours):

```powershell
cd "c:\Users\LEGION\Documents\CIT Lectures\Eschatology"
git remote add origin https://github.com/YOUR_USERNAME/REPO_NAME.git
git branch -M main
git push -u origin main
```

If GitHub asks for login, use your username and a **Personal Access Token** as the password (Settings → Developer settings → Personal access tokens).

---

## Option B: Use GitHub CLI (create repo from terminal)

1. Install: **https://cli.github.com/** then run `gh auth login`
2. Then:

```powershell
cd "c:\Users\LEGION\Documents\CIT Lectures\Eschatology"
gh repo create eschatology-audio --private --source=. --remote=origin --push
```

Use `--public` instead of `--private` if you want the repo public.

---

After pushing, you can delete this file or keep it for reference.
