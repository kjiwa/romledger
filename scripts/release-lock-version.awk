$0 == "name = \"romledger\"" { found = 1; next }
found && /^version = / { gsub(/version = "|"/, ""); print; exit }
