.findings[]
| select(.key == $key)
| "\(.title)\n\n\(.detail)\n\nThe weekly canary found this."
