# Catalyst Terminal Shell Profile

# Prompt
export PS1='\[\033[1;36m\]catalyst\[\033[0m\]@\[\033[1;35m\]terminal\[\033[0m\]:\[\033[1;34m\]\w\[\033[0m\]\$ '

# Environment
export TERM=xterm-256color
export EDITOR=vim

# Catalyst aliases (public endpoints that work without auth)
alias chealth='curl -s "$CATALYST_API_URL/health" | jq'
alias cinfo='curl -s "$CATALYST_API_URL/info" | jq'

# Auth-requiring aliases (set CATALYST_TOKEN first: export CATALYST_TOKEN=<jwt>)
alias cquery='function _cquery() { curl -s "$CATALYST_API_URL/query/sql" -H "Content-Type: application/json" -H "Authorization: Bearer $CATALYST_TOKEN" -d "{\"query\": \"$1\"}" | jq; }; _cquery'
alias ctables='curl -s "$CATALYST_API_URL/catalog/tree" -H "Authorization: Bearer $CATALYST_TOKEN" | jq'
alias cnamespaces='curl -s "$CATALYST_API_URL/catalog/namespaces" -H "Authorization: Bearer $CATALYST_TOKEN" | jq'

# Helper: add scripts to path
export PATH="/home/catalyst/terminal/scripts:$PATH"

# Welcome message
echo ""
echo "  Catalyst Terminal"
echo "  API: ${CATALYST_API_URL:-not configured}"
if [ -z "$CATALYST_TOKEN" ]; then
    echo "  Auth: export CATALYST_TOKEN=<jwt> for authenticated API calls"
fi
echo "  Type 'claude' to start the AI assistant"
echo ""
