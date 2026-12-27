'use strict';

// Shared by the desktop and the phone interface.

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

// Messages. Model text is only ever inserted as text, never as HTML.

function addInline(parent, text) {
  const pattern = /`([^`]+)`|\*\*([^*]+)\*\*/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    parent.append(text.slice(last, match.index));
    parent.append(match[1] ? make('code', '', match[1]) : make('strong', '', match[2]));
    last = match.index + match[0].length;
  }
  parent.append(text.slice(last));
}

function addFormatted(parent, text) {
  text.split(/```[^\n]*\n?/).forEach((part, index) => {
    if (index % 2) {
      parent.append(make('pre', '', part.trimEnd()));
      return;
    }
    let list = null;
    for (const line of part.split('\n')) {
      const item = line.match(/^\s*(?:[-*]|(\d+)\.)\s+(.*)/);
      if (item) {
        const tag = item[1] ? 'ol' : 'ul';
        if (!list || list.localName !== tag) {
          list = make(tag);
          parent.append(list);
        }
        const row = make('li');
        addInline(row, item[2]);
        list.append(row);
      } else {
        list = null;
        if (!line.trim()) continue;
        const heading = line.match(/^#+\s+(.*)/);
        const paragraph = make('p');
        addInline(heading ? paragraph.appendChild(make('strong')) : paragraph, heading ? heading[1] : line);
        parent.append(paragraph);
      }
    }
  });
}

const toolLabel = name => {
  const words = name.replaceAll('_', ' ');
  return words[0].toUpperCase() + words.slice(1);
};
