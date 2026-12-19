Public keys (`*.pub`) put here are added to the test cluster's `catena` user at every
start, so catena can read files over ssh from your machine:

    cp ~/.ssh/id_ed25519.pub dev/slurm/ssh/me.pub
    docker compose restart slurm

Then `ssh -p 2222 catena@127.0.0.1` works, and a profile can use
`ssh_files: -p 2222 catena@127.0.0.1`. Keys here are ignored by git.
