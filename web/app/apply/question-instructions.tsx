'use client';

import { Fragment, useEffect, useState, type ReactNode } from 'react';

function instructionNode(node: Node, index: number): ReactNode {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent;
  if (!(node instanceof HTMLElement) || node.matches('script,style,template,[hidden]')) return null;
  const children = Array.from(node.childNodes, instructionNode);
  if (node instanceof HTMLAnchorElement) {
    const href = node.getAttribute('href')?.trim();
    if (href && /^https:\/\//i.test(href) && URL.canParse(href)) {
      const url = new URL(href);
      if (!url.username && !url.password) {
        return <a key={index} href={url.href} target="_blank" rel="noopener noreferrer">{children}</a>;
      }
    }
  }
  return <Fragment key={index}>{children}{node.matches('p,div,li,br') && <br/>}</Fragment>;
}

export function QuestionInstructions({description}: {description: string}) {
  const [content, setContent] = useState<ReactNode>(null);
  useEffect(() => {
    const template = document.createElement('template');
    template.innerHTML = description;
    setContent(Array.from(template.content.childNodes, instructionNode));
  }, [description]);
  if (!content || /^(?:select|choose one)[. …]*$/i.test(description.trim())) return null;
  return <div className="graphite-instructions"><p className="graphite-detail">{content}</p></div>;
}
