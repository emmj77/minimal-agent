# Minimal Agent — msg() shim (self-contained port of LA's msg/msg_str/_la_fill).
# Reads the flattened catalog at $MA_ROOT/assets/texts.tsv (key<TAB>text). Lets the
# unity/krita/... tools print their proper refusal/error strings without any LA dependency.
# toolrun sources this before running a tool whose command uses $(msg ...).
_msg_lookup() {
  # _msg_lookup <key> : the text for key, or nothing
  awk -F'\t' -v k="$1" '$1 == k { print $2 ; exit }' "$MA_ROOT/assets/texts.tsv" 2>/dev/null
}
msg_str() { [ -n "${1:-}" ] || return 1 ; _msg_lookup "$1" ; }
msg_has() { [ -n "$(msg_str "${1:-}")" ] ; }
_msg_fill() {
  # _msg_fill <text> <arg...> : every $TOKEN in the text takes the next argument, in order
  _txt=${1:-}
  [ $# -gt 0 ] && shift
  printf '%s\n' "$_txt" "$@" | awk '
    NR == 1 { t = $0 ; next }
    { a[++n] = $0 }
    END {
      i = 0 ; out = "" ; s = t
      while (match(s, /\$[A-Za-z_][A-Za-z0-9_]*/)) {
        i++
        tok = substr(s, RSTART, RLENGTH)
        repl = (i <= n) ? a[i] : tok
        out = out substr(s, 1, RSTART - 1) repl
        s = substr(s, RSTART + RLENGTH)
      }
      print out s
    }'
}
msg() {
  _k=${1:-}
  [ $# -gt 0 ] && shift
  [ -n "$_k" ] || return 1
  _t=$(msg_str "$_k") || return 1
  [ -n "$_t" ] || _t="no-text:$_k"
  if [ $# -gt 0 ]; then
    case $_t in
      *%*)  _t=$(printf "$_t" "$@") ;;      # text carries %s
      *\$*) _t=$(_msg_fill "$_t" "$@") ;;   # text carries $TOKENS
    esac
  fi
  printf '%s\n' "$_t"
}
