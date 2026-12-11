/**
 * Display-only rewriting for message text. These are pure string -> string
 * helpers: stored messages and copy payloads keep their original text, and the
 * transcript only changes how that text is presented.
 */

// A scheme-prefixed URL, a /resource/ URL, or a path under the repo root.
// The URL alternatives come first so a repo path embedded inside a URL is
// never rewritten: the match starts at the URL itself, so the inner path is
// never tested on its own. Paths outside the repo root (e.g. /usr/lib/R) are
// not matched at all.
const URL_OR_REPO_PATH =
  /(?:https?:\/\/|file:\/\/|data:)[^\s`<>"']+|\/resource\/[^\s`<>"']+|\/home\/[^/\s]+\/github\/smart-cyto(?:\/[^\s`<>"')\]}]*)?/g;

// `.../workdir/users/<uid>/.smart-cyto/<session_id>/<rest>` -> `<rest>`.
const SESSION_PATH =
  /^\/home\/[^/]+\/github\/smart-cyto\/workdir\/users\/[^/]+\/\.smart-cyto\/[^/]+(?:\/(.*))?$/;

// Any other repo path -> repo-relative.
const REPO_PATH = /^\/home\/[^/]+\/github\/smart-cyto(?:\/(.*))?$/;

function shortenRepoPath(match: string): string {
  const session = SESSION_PATH.exec(match);
  if (session) return session[1] || ".";
  const repo = REPO_PATH.exec(match);
  if (repo) return repo[1] || ".";
  return match;
}

/**
 * Rewrite absolute paths under the repo root to relative ones. `/resource/`
 * URLs and scheme-prefixed URLs are left byte-identical, as is every path
 * outside the repo.
 */
export function displayPaths(text: string): string {
  return text.replace(URL_OR_REPO_PATH, (match) =>
    /^(?:https?:\/\/|file:\/\/|data:)/.test(match) ||
    match.startsWith("/resource/")
      ? match
      : shortenRepoPath(match)
  );
}

const IMAGE_EXTENSION = /\.(png|jpe?g|gif|webp|svg)(\?[^)\s]*)?$/i;

function directiveToMarkdown(url: string): string {
  return IMAGE_EXTENSION.test(url) ? `![figure](${url})` : `[${url}](${url})`;
}

/**
 * Turn `@url:` directives into markdown. A directive in a fenced code block is
 * a code sample, not a rendering instruction, so it stays literal.
 */
export function renderUrlDirectives(text: string): string {
  return text
    .split(/(```[\s\S]*?```|```[\s\S]*$)/g)
    .map((segment, index) =>
      index % 2 === 1
        ? segment
        : segment.replace(
            /@url:\s*(?:`((?:https?:\/\/|\/resource\/)[^`\n]+)`|(https?:\/\/[^\s`<>()]*))/g,
            (_match, backticked: string | undefined, bare: string | undefined) =>
              directiveToMarkdown(backticked ?? bare ?? "")
          )
    )
    .join("");
}

/** Both display rewrites, in the order the transcript needs them. */
export function formatMessageText(text: string): string {
  return renderUrlDirectives(displayPaths(text));
}
