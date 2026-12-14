import { Fragment } from 'react';

const links = /\[([^\]\n]+)\]\((https?:\/\/[^\s<>]+?)\)(?=\s|$|[.,!?])|(https?:\/\/[^\s<>]+)/giu;

export function AnswerText({ text }: { text: string }) {
  const parts = [];
  let cursor = 0;
  for (const match of text.matchAll(links)) {
    const raw = match[2] || match[3];
    let url: URL;
    try { url = new URL(raw); } catch { continue; }
    parts.push(<Fragment key={match.index}>{text.slice(cursor, match.index)}
      <a href={url.href} title={url.href} target="_blank" rel="noopener noreferrer">
        {match[1] || url.hostname}
      </a>
    </Fragment>);
    cursor = match.index + match[0].length;
  }
  return <p>{parts}{text.slice(cursor)}</p>;
}
