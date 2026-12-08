.[]
| select((.state | ascii_upcase) == "OPEN")
| select(.title | startswith($prefix))
| "\(.number) \(.title[($prefix | length):])"
