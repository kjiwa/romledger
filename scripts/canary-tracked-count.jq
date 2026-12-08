[
  .[]
  | select(.title == $title)
  | select((.state | ascii_upcase) == "OPEN"
    or (.stateReason // "" | ascii_upcase) == "NOT_PLANNED")
]
| length
