# parse-call.jq – turns a PreToolUse call into lines guard-bash.sh can check.
#
# Line 1: "ok", agent, tool, path, glob. For Bash, one line per simple command
# follows: "|" or "-" (reads from a pipe or not), the command name without its
# directory, then its arguments. Redirections are lines of their own, named
# "<>". Fields are separated by \u001f. "!unparsed" and "!download" are markers
# the hook denies.
#
# Splitting respects quotes, comments and heredocs, and looks inside $(...),
# backticks, sh -c, eval, xargs, find -exec, docker/podman exec and
# mise x --, so a rule sees the command that runs, not the text around it.

# ── Lexing ───────────────────────────────────────────────────────────────────
# "in" is the inside of a $( ), with nested quotes and parentheses.
def DEF: "(?<in>(?:\\\\[\\s\\S]|'[^']*'|\"(?:\\\\[\\s\\S]|\\$\\(\\g<in>\\)|[^\"\\\\])*\"|[^()'\"\\\\]|\\(\\g<in>\\))*){0}";
def SUB: "\\$\\(\\g<in>\\)|`(?:\\\\[\\s\\S]|[^`\\\\])*`";
def SQ: "'[^']*'";
def ANSI: "\\$'(?:\\\\[\\s\\S]|[^'\\\\])*'";
def DQ: "\"(?:\\\\[\\s\\S]|\\$\\(\\g<in>\\)|[^\"\\\\])*\"";
def ESC: "\\\\[\\s\\S]";
def PIECE: "\(ANSI)|\(SUB)|\(SQ)|\(DQ)|\(ESC)|[^\\s;&|()<>'\"`\\\\$]+|\\$";
def COMMENT: "(?:(?<=[\\s;&|()])|\\A)#[^\\n]*";
def REDIR: "(?:&|[0-9]+)?(?:<<<|<<-?|<>|<&|>>|>&|>\\||<|>)";
def TOKEN: "\(DEF)(?:\(COMMENT)|\(REDIR)|(?:\(PIECE))+|\\|\\||&&|\\|&?|[;&()\\n]|['\"`\\\\])";
def tokens: [match(TOKEN; "g").string | select(test("\\A#") | not)];

# $VAR and ${VAR}, when the same command assigned a literal value.
def expand($env): gsub("\\$(?:\\{(?<a>[A-Za-z_][A-Za-z0-9_]*)\\}|(?<b>[A-Za-z_][A-Za-z0-9_]*))";
  . as $m | ($m.a // $m.b) as $n | $env[$n] // "$\($n)");

def inner: if startswith("$(") then .[2:-1] else .[1:-1] end;
# A word as {v: its value, subs: the scripts its substitutions run}.
def word($env):
  [match(DEF + "(?:" + PIECE + ")"; "g").string
   | if test("\\A(\\$\\(|`)") then {v: "$SUB", subs: [inner]}
     elif startswith("$'") then {v: .[2:-1], subs: []}
     elif startswith("'") then {v: .[1:-1], subs: []}
     elif startswith("\"") then .[1:-1]
       | {subs: [match(DEF + "(?:" + ESC + "|(?<s>" + SUB + "))"; "g").string | select(startswith("\\") | not) | inner],
          v: (gsub(DEF + "(?:" + SUB + ")"; "$SUB") | gsub("\\\\(?<c>[\"\\\\$`])"; .c) | expand($env))}
     elif startswith("\\") then {v: .[1:], subs: []}
     else {v: ., subs: []} end]
  | {v: (map(.v) | join("") | if test("'") then . else expand($env) end), subs: (map(.subs) | add // [])};

# A heredoc starts at a << outside quotes, substitutions and arithmetic:
# rg '<<EOF', $((1<<N)) and <<< are not markers. The delimiter is read from
# the original line, so a quoted delimiter such as <<'EOF' still counts.
def heredoc_markers($l):
  [$l | match("\(DEF)(?:\(ANSI)|\(SQ)|\(DQ)|\(SUB))"; "g") | {offset, length}] as $spans
  | (reduce $spans[] as $m ({s: "", at: 0};
        .s += ($l[.at:$m.offset] + (" " * $m.length)) | .at = ($m.offset + $m.length))
     | .s += $l[.at:] | .s) as $mask
  | [$mask | match("<<"; "g") | .offset]
  | map(select($mask[. + 2:. + 3] != "<"))
  | map($l[.:] | match("^<<(?<d>-?)[ \\t]*(?<q>[\\\\'\"]?)(?<e>[A-Za-z_][A-Za-z0-9_.-]*)") | .captures
        | {dash: (.[0].string == "-"), raw: (.[1].string != ""), end: .[2].string, body: [],
           shell: ($l | test("(\\A|[\\s;&|/(])(ba|da|z)?sh\\b"))})
  | map(select(.end | length > 0));

# Heredoc bodies are data: cut them out. Keep them as scripts only when a
# shell reads them, or their substitutions when the shell expands them.
def heredocs:
  reduce split("\n")[] as $l ({text: [], bodies: [], wait: []};
    if (.wait | length) > 0 then
      .wait[0] as $w
      | if ($l | if $w.dash then sub("\\A\\t+"; "") else . end) == $w.end
        then .bodies += [$w] | .wait |= .[1:]
        else .wait[0].body += [$l] end
    else .text += [$l]
      | .wait = heredoc_markers($l)
    end)
  | {text: (.text | join("\n")),
     scripts: [(.bodies + .wait)[] | (.body | join("\n")) as $b
       | if .shell then $b elif .raw then empty
         else $b | match(DEF + "(?:" + ESC + "|" + SUB + ")"; "g").string | select(startswith("\\") | not) | inner end]};

# ── Commands ─────────────────────────────────────────────────────────────────
def q: map(@sh) | join(" ");
def base: sub("\\A.*/(?=[^/])"; "");
# Drop leading options; those matching $val take the next word as their value.
def drop_opts($val):
  if length == 0 then .
  elif .[0] == "--" then .[1:]
  elif .[0] | test($val) then .[2:] | drop_opts($val)
  elif .[0] | test("\\A-.") then .[1:] | drop_opts($val)
  else . end;

def shell_args($c):   # words after the shell's name -> {script} | {file} | {syntax} | {}
  if length == 0 then {}
  elif .[0] | test("\\A--(rcfile|init-file)\\z") then .[2:] | shell_args($c)
  elif .[0] | test("\\A--") then .[1:] | shell_args($c)
  elif .[0] | test("\\A[-+][A-Za-z]+\\z") then
    .[0] as $o | ($o | startswith("-")) as $on
    | if $on and ($o | test("n")) then {syntax: true}   # -n runs nothing
      elif $on and ($o | test("s")) then {}   # -s reads the script from stdin
      else .[(if $o | test("[oO]") then 2 else 1 end):] | shell_args($c or ($on and ($o | test("c")))) end
  elif $c then {script: .[0], args: .[1:]}
  elif .[0] == "-" then {}
  else {file: .} end;

def script($env; $depth): def simple($pipe; $d):
    if length == 0 then empty
    elif $d > 12 then ["-", "!unparsed"]
    else . as $w | (.[0] | base) as $n | .[1:] as $r
    | if ($n | test("\\A(if|then|elif|else|do|while|until|!|\\{|time|nohup|exec|command|builtin|nice|sudo|doas|env|timeout|gtimeout|xargs|stdbuf|setsid|caffeinate|watch|parallel|trap|uv|eval)\\z") | not)
         and ($w[0] | test("\\A[A-Za-z_][A-Za-z0-9_]*\\+?=") | not)
         and ($n | test("\\A((ba|da|z|k)?sh|mise|find|docker|podman|source|\\.)\\z") | not)
      then
        # an unresolved $ENGINE stands for docker or podman
        [$pipe, (if $w[0] | test("\\A\\$\\{?[A-Za-z_]*(engine|docker|podman)[A-Za-z_]*\\}?\\z"; "i") then "docker" else $n end)] + $r
        | if .[1] == "docker" and $n != "docker" then (["docker"] + $r | simple($pipe; $d + 1)) else . end
      elif $w[0] | test("\\A[A-Za-z_][A-Za-z0-9_]*\\+?=") then $r | simple($pipe; $d + 1)
      elif $n == "command" and ($r[0] // "" | test("\\A-[vV]")) then empty
      elif $n == "eval" then $r | join(" ") | script($env; $d + 1)
      elif $n == "trap" then $r | drop_opts("\\A\\z") | .[0] // "" | script($env; $d + 1)
      elif $n == "env" and any($r[]; test("\\A(-S|--split-string)")) then
        [$r[] | sub("\\A(-S|--split-string=?)"; "")] | join(" ") | script($env; $d + 1)
      elif $n | test("\\A(timeout|gtimeout)\\z") then $r | drop_opts("\\A(-k|-s|--kill-after|--signal)\\z") | .[1:] | simple($pipe; $d + 1)
      elif $n == "uv" then
        if $r[0] == "run" then $r[1:] | drop_opts("\\A(--with|--python|-p|--directory|--project|--extra|--group|--env-file)\\z") | simple($pipe; $d + 1)
        else [$pipe, $n] + $r end
      elif $n | test("\\A((ba|da|z|k)?sh)\\z") then
        ($r | shell_args(false)) as $s
        | if $s.script then
            (reduce range(0; 10) as $i ($s.script;
               if $s.args[$i] then gsub("\\$(\($i)|\\{\($i)\\})"; $s.args[$i]) else . end) | script($env; $d + 1))
          elif $s.syntax then empty
          elif $s.file then $s.file | simple("-"; $d + 1)
          else [$pipe, "sh"] + $r end
      elif $n | test("\\A(source|\\.)\\z") then ([$pipe, "source"] + $r), ($r | simple("-"; $d + 1))
      elif $n == "find" then
        ([$pipe, "find"] + $r),
        ($r | . as $a | indices(["-exec"], ["-execdir"], ["-ok"], ["-okdir"])[] as $i
         | $a[$i + 1:] | .[:(index(";") // index("+") // length)] | simple("-"; $d + 1))
      elif $n == "mise" then
        ($r | drop_opts("\\A(-C|--cd|-E|--env|-j|--jobs|-P|--profile)\\z")) as $m
        | if ($m[0] // "" | test("\\A(x|exec)\\z")) then
            ($m | index("--")) as $i | (if $i then $m[$i + 1:] else [] end) as $p
            | ([$pipe, "mise", "x"] + $p), ($p | simple($pipe; $d + 1))
          else [$pipe, "mise"] + $m end
      elif $n | test("\\A(docker|podman)\\z") then
        ([$pipe, $n] + $r),
        ($r | drop_opts("\\A(--context|-c|-H|--host|--config|-l|--log-level|--connection|--url|--identity|--root|--runroot|--tlscacert|--tlscert|--tlskey)\\z")
         | if .[0] == "container" then .[1:] else . end
         | select(.[0] == "exec") | .[1:]
         | drop_opts("\\A(-e|--env|-u|--user|-w|--workdir|--env-file|--detach-keys)\\z") | .[1:] | simple("-"; $d + 1))
      else   # plain prefixes: drop the word, its options and their values
        $r | drop_opts({sudo: "\\A(-[ugpCTUDRrth]|--user|--group|--prompt|--close-from|--chdir|--host|--other-user|--role|--type|--command-timeout)\\z", env: "\\A(-u|-C|--unset|--chdir)\\z", nice: "\\A-n\\z",
              xargs: "\\A(-[nPILsEdaJRS]|--arg-file|--delimiter|--eof|--max-args|--max-chars|--max-lines|--max-procs|--process-slot-var)\\z", stdbuf: "\\A-[ioe]\\z", exec: "\\A-a\\z", watch: "\\A(-n|--interval)\\z", parallel: "\\A(-j|--jobs)\\z",
              time: "\\A-[fo]\\z"}[$n] // "\\A\\z") | simple($pipe; $d + 1)
      end
    end;
  # one script without its heredoc bodies
  def body($env; $depth):
  if $depth > 12 then ["-", "!unparsed"] else
  # for x in a b; do ...: check the loop once per literal value
  (capture("\\A(?<a>(?:[\\s\\S]*?[;&|(\\n]\\s*(?:(?:do|then|else)\\s+)?)?)for\\s+(?<n>[A-Za-z_][A-Za-z0-9_]*)\\s+in\\s+(?<w>[^;\\n$`()'\"\\\\]*)[;\\n](?<z>[\\s\\S]*)") // null) as $for
  | if $for and ($for.w | test("\\S")) and ([$for.w | splits("\\s+")] | length) <= 30 then
      ([$for.w | splits("\\s+") | select(. != "")] | unique[]) as $v
      | "\($for.a) \($for.n)=\($v); \($for.z)" | body($env; $depth + 1)
    else
  tokens as $t
  # literal assignments anywhere in this script, resolved twice for A=$B
  | (reduce ($t[], $t[]) as $x ($env;
      if $x | test("\\A[A-Za-z_][A-Za-z0-9_]*=") then
        ($x | capture("\\A(?<n>[A-Za-z_][A-Za-z0-9_]*)=(?<v>[\\s\\S]*)")) as $c
        | . as $e | ($c.v | word($e).v) as $v
        | if $v | test("\\$SUB|\\$\($c.n)\\b") then del(.[$c.n]) else .[$c.n] = $v end
      else . end)) as $env2
  | reduce $t[] as $x ({cmds: [], cur: [], raw0: null, pipe: "-", redir: null, subs: [], bad: false};
      if $x | test("\\A['\"`\\\\]\\z") then .bad = true
      elif ($x | test("\\A(&&|\\|\\||\\|&?|[;&()\\n])\\z")) or $x == "{" or $x == "}" then
        .cmds += [{w: .cur, p: .pipe, raw0: .raw0}] | .cur = [] | .raw0 = null | .redir = null
        | .pipe = (if $x | test("\\A\\|&?\\z") then "|" else "-" end)
      elif $x | test("\\A(&|[0-9]+)?[<>]") then .redir = $x
      else ($x | word($env2)) as $v | .subs += $v.subs
        | if .redir then
            (if .redir == "<<<" and (.cur[0] // "" | test("(\\A|/)(ba|da|z)?sh\\z")) then .subs += [$v.v] else . end)
            | (if .redir | test("<<|&\\z") then . else .cmds += [{w: ["<>", $v.v], p: "-", redir: true}] end) | .redir = null
          else .cur += [$v.v] | .raw0 //= $x end
      end)
  | .cmds += [{w: .cur, p: .pipe, raw0: .raw0}]
  | (if .bad then ["-", "!unparsed"] else empty end),
    (.subs[] | script($env2; $depth + 1)),
    (.cmds[] | if .redir then ["-"] + .w
       # CMD="git push"; $CMD: an unquoted variable splits into words
       elif (.raw0 // "" | test("\\A\\$\\{?[A-Za-z_]")) and (.w[0] | test("\\s")) then
         ([.w[0]] + [.w[1:] | q] | join(" ")) | script($env2; $depth + 1)
       else .p as $p | .w | simple($p; 0) end)
  end end;
  if $depth > 12 then ["-", "!unparsed"] else
  gsub("\\\\\\n"; " ") | heredocs as $h
  | (if $h.text | test("(\\A|[\\s;&|(])((ba|da|z)?sh|source|\\.|eval)\\s+(-c\\s+)?[\"']?(<\\(|\\$\\(|`)\\s*(curl|wget)\\b") then ["-", "!download"] else empty end),
    ($h.scripts[] | script($env; $depth + 1)),
    ($h.text | body($env; $depth))
  end;

def line: map(gsub("[\n\u001f]"; " ")) | join("\u001f");
.tool_input as $i
| (["ok", .agent_type // "", .tool_name // "", $i.file_path // $i.notebook_path // $i.path // "", $i.glob // ""] | line),
  (select(.tool_name == "Bash") | $i.command // "" | script({}; 0) | line)
