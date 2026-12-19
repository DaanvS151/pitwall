# Pitwall bootstrap: authorise the Pitwall agent key on the Oracle VPS (plex-relay).
# Run ONCE on plex-relay as your normal login user (e.g. ubuntu). Paste into the shell.
# To revoke later: remove the pitwall-agent line from ~/.ssh/authorized_keys
mkdir -p ~/.ssh && chmod 700 ~/.ssh
grep -qF 'pitwall-agent@daan-canvas' ~/.ssh/authorized_keys 2>/dev/null || echo 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAII4mCG9NddeVWSuX3BmF9vH3+kwaeDcobu93g2u207mQ pitwall-agent@daan-canvas' >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
echo "PITWALL SSH READY on $(hostname) - login user: $(whoami)"
