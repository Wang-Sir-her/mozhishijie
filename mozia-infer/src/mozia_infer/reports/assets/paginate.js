    function paginate() {
      const responsive = [...document.styleSheets[0].cssRules].filter(rule =>
        rule instanceof CSSMediaRule && rule.conditionText.startsWith('screen'));
      const queries = responsive.map(rule => rule.media.mediaText);
      responsive.forEach(rule => { rule.media.mediaText = 'not all'; });
      const main = document.querySelector('main');
      main.style.width = '210mm';
      try {
        main.querySelectorAll('.sheet.report').forEach(flowChapter);
      } finally {
        main.style.removeProperty('width');
        responsive.forEach((rule, index) => { rule.media.mediaText = queries[index]; });
      }
    }

    function flowChapter(first) {
      let page = first;
      const blocks = [...first.children].slice(1);
      for (const block of blocks) block.remove();
      const height = page.getBoundingClientRect().height;
      const footer = document.querySelector('#page-footer').content.firstElementChild.cloneNode(true);
      footer.textContent = '00';
      page.append(footer);
      const bottom = height - parseFloat(getComputedStyle(page).paddingBottom) - footer.offsetHeight
        - parseFloat(getComputedStyle(page).rowGap) - 6;
      footer.remove();
      const exceeds = () => page.lastElementChild.getBoundingClientRect().bottom - page.getBoundingClientRect().top > bottom;

      function advance() {
        const next = document.createElement('section');
        next.className = 'sheet report';
        next.dataset.continues = first.id;
        page.after(next);
        addHeader(next);
        page = next;
      }
      for (const block of blocks) {
        if (!block.classList.contains('flow')) {
          page.append(block);
          if (exceeds() && page.children.length > 2) {
            advance();
            page.append(block);
          }
          continue;
        }
        const body = block.querySelector('tbody');
        const rows = [...body.rows];
        page.append(block);
        if (!exceeds()) continue;
        const tableHeight = block.offsetHeight;
        block.remove();
        if (tableHeight < 480 && page.children.length > 1) {
          advance();
          page.append(block);
          continue;
        }
        body.replaceChildren();
        function startTable() {
          const fragment = block.cloneNode(true);
          page.append(fragment);
          return fragment.querySelector('tbody');
        }
        let target = startTable();
        function continueTable() {
          if (!target.rows.length) target.closest('.flow').remove();
          advance();
          target = startTable();
        }
        for (const [index, original] of rows.entries()) {
          let row = original;
          target.append(row);
          const available = bottom - (row.getBoundingClientRect().top - page.getBoundingClientRect().top);
          const splitHere = row.offsetHeight > bottom - 160 && available > 130;
          if (exceeds() && !splitHere && (target.rows.length > 1 || page.children.length > 2)) {
            row.remove();
            const carry = (target.rows.length === 1 && page.children.length > 2) ||
              (index === rows.length - 1 && target.rows.length > 2);
            const previous = carry ? target.lastElementChild : null;
            previous?.remove();
            continueTable();
            if (previous) {
              target.append(previous, row);
              if (exceeds()) {
                row.remove();
                continueTable();
              }
            }
            target.append(row);
          }
          while (exceeds()) {
            const cell = row.querySelector('.value');
            const characters = Array.from(cell.textContent);
            let fit = 0, upper = Math.min(characters.length, 8192);
            while (fit < upper) {
              const middle = Math.ceil((fit + upper) / 2);
              cell.textContent = characters.slice(0, middle).join('');
              if (exceeds()) upper = middle - 1;
              else fit = middle;
            }
            if (!fit) throw new Error('单行内容超出页面可排版范围');
            cell.textContent = characters.slice(0, fit).join('');
            row = row.cloneNode(true);
            row.removeAttribute('id');
            row.querySelector('.value').textContent = characters.slice(fit).join('');
            continueTable();
            target.append(row);
          }
        }
      }
    }
