const svg = document.getElementById('eval-chart');
const table = document.getElementById('eval-costs');
const totals = document.getElementById('eval-totals');
const money = (value) => `$${value.toFixed(value >= 1 ? 2 : 3)}`;
const number = new Intl.NumberFormat('en-US');

function addSvg(tag, attrs, text) {
  const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, value);
  if (text) element.textContent = text;
  svg.append(element);
}

function render({ costs, totals: scores }) {
  const names = { A: 'Values only', B: 'Pasted formulas and values', C: 'WorkbookTrace tools' };
  totals.textContent = Object.entries(scores).map(([condition, score]) =>
    `${names[condition]} ${score.correct}/${score.questions} (${score.perfect}/${score.runs} perfect runs)`,
  ).join(' · ');

  const floor = 0.01;
  const ceiling = 2;
  const baseline = 112;
  const y = (value) => baseline - 100 * Math.log(value / floor) / Math.log(ceiling / floor);
  for (const tick of [2, 1, 0.1, 0.01]) {
    const height = y(tick);
    addSvg('path', { class: 'eval-gridlines', d: `M47 ${height}H343` });
    addSvg('text', { class: 'eval-ticks', x: 43, y: height + 4, 'text-anchor': 'end' }, `$${tick.toFixed(2)}`);
  }
  addSvg('path', { class: 'eval-axis', d: `M47 12V${baseline}H343` });

  for (const [index, { formulas, models }] of costs.entries()) {
    const center = 96 + index * 98;
    const line = document.createElement('tr');
    const label = document.createElement('th');
    label.scope = 'row';
    label.textContent = number.format(formulas);
    line.append(label);
    for (const [modelIndex, { B, C }] of Object.values(models).entries()) {
      const x = center - 34 + modelIndex * 38;
      for (const [bar, value] of [B, C].entries()) {
        const data = document.createElement('td');
        data.textContent = money(value);
        line.append(data);
        addSvg('rect', {
          class: bar === 0 ? 'eval-whole' : 'eval-tools',
          x: x + bar * 16, y: y(value), width: 13, height: baseline - y(value),
        });
      }
      addSvg('text', { class: 'eval-ticks', x: x + 15, y: 127, 'text-anchor': 'middle' }, modelIndex === 0 ? 'S' : 'G');
    }
    table.append(line);
    addSvg('text', { class: 'eval-ticks', x: center, y: 145, 'text-anchor': 'middle' }, label.textContent);
  }
  addSvg('text', { class: 'eval-ticks', x: 343, y: 157, 'text-anchor': 'end' }, 'Formulas');
}

fetch(new URL('./benchmark.json', import.meta.url))
  .then((response) => {
    if (!response.ok) throw new Error('Results are unavailable.');
    return response.json();
  })
  .then(render)
  .catch(() => { totals.textContent = 'The benchmark results could not be loaded.'; });
