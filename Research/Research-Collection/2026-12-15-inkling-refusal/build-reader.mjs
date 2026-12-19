// From this directory run "node build-reader.mjs". Requires Pandoc and Node.js.
import { readFileSync, writeFileSync } from 'node:fs'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'

const here = dirname(fileURLToPath(import.meta.url))
const source = join(here, 'README.md')
const output = join(here, 'report.html')
const html = execFileSync('pandoc', ['-f', 'gfm', '-t', 'html5', '--wrap=none', source], {encoding: 'utf8'}).replace(/\r\n/g, '\n')
const chapters = Array.from(html.matchAll(/<h2 id="([^"]+)">(.+?)<\/h2>/g))
const toc = chapters.map(([,id,title]) => '<a href="#' + id + '">' + title + '</a>').join('\n')
const files = Array.from(html.matchAll(/href="(evidence\/[^"]+\.csv)"/g), m => basename(m[1]))
const attached = files.map((file,i) => '<a download="' + file + '" href="data:text/csv;charset=utf-8;base64,' + readFileSync(join(here,'evidence',file)).toString('base64') + '">' + ['Inkling 三版计数','13 对模型能力差值','心理对话干预','24 组回复条件'][i] + ' ↓</a>').join('\n')
const title = html.match(/<h1[^>]*>(.+?)<\/h1>/)[1]
if (files.length !== 4 || chapters.length < 5 || !html.includes('<p>设 OR-Bench 权重')) throw Error('Expected report structure is missing.')
const widget = `
<section id="mix" aria-labelledby="mix-name">
  <div class="measure">
    <div><small>题库构成敏感性分析</small>
      <div id="mix-name">改变题库比例，总命中率会怎样？</div>
    </div>
    <div class="value"><span>合成命中率</span><output id="rate" for="weight" aria-live="polite">38.1%</output></div>
  </div>
  <div class="two"><label for="weight">OR-Bench 权重 <b id="or">83.4%</b></label>
  <span>XSTest 权重 <b id="xs">16.6%</b></span></div>
  <input type="range" id="weight" min="0" max="784" step="1" value="654" aria-describedby="hint">
  <div class="two poles"><span>仅 XSTest</span><span>仅 OR-Bench</span></div>
  <div class="actions">
    <button data-weight="654" aria-pressed="true">还原样本比例</button>
    <button data-weight="392" aria-pressed="false">两套题等权</button>
    <span id="delta">与原样本相同</span>
  </div>
  <p id="hint">仅重加权，没有新增观测。两组命中率固定为 296/654 和 3/130，差值按未舍入比例计算。</p>
</section>`
const body = html.replaceAll('<table>', '<div role="region" tabindex="0" aria-label="数据表，可横向滚动" class="table-scroll"><table>').replaceAll('</table>', '</table></div>').replace(/<p>设 OR-Bench 权重[^\n]+?<\/p>/, s => s + widget)
const page = `<!doctype html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light">
<title>${title} · 2026.12.15</title>
<style>
:root{--ink:#182e36;--teal:#00695f;--dim:#516672;--line:#d5e1e3;--pale:#ecf6f4;--serif:"Songti SC","STSong","Noto Serif CJK SC","SimSun",serif}
*{box-sizing:border-box}
body{margin:0;background:white;color:var(--ink);font-family:system-ui,"PingFang SC","Microsoft YaHei",sans-serif;font-size:17px;line-height:1.92;text-rendering:optimizeLegibility;font-variant-numeric:tabular-nums}
a{color:var(--teal);text-decoration:underline;text-underline-offset:.24em;text-decoration-color:#96bdb7;text-decoration-thickness:1px;overflow-wrap:anywhere}
a:hover{text-decoration-color:currentColor}
:focus-visible{outline:3px solid #d8984b;outline-offset:3px}
header,main,footer{width:min(1190px,92%);margin:auto}
header,footer{display:flex;justify-content:space-between;gap:1rem;align-items:baseline;padding:1.25rem 0 .7rem;border-bottom:2px solid var(--ink);font-size:.82rem;letter-spacing:.08em;color:var(--dim)}
header b{color:var(--teal)}
main{display:grid;grid-template-columns:minmax(0,820px) minmax(206px,1fr);column-gap:clamp(32px,5vw,88px);justify-content:space-between}
article{min-width:0;grid-row:1;grid-column:1}
nav{grid-column:2;align-self:start;position:sticky;top:0;padding-top:3.4rem;font-size:.88rem;line-height:1.55;max-height:98vh;overflow:auto}
nav h2{font-family:inherit;letter-spacing:.13em;font-size:.78rem;margin:0 0 .7rem;border:0;padding:0;color:var(--dim)}
nav a{display:block;text-decoration:none;color:var(--dim);padding:.45rem 0 .45rem .85rem;border-left:2px solid var(--line)}
nav a:hover,nav a[aria-current="location"]{color:var(--teal);border-left-color:var(--teal);background:linear-gradient(90deg,var(--pale),white)}
nav .files{margin-top:1.8rem}
nav .files a{font-size:.82rem;color:var(--teal);padding-block:.34rem}
h1,h2{font-family:var(--serif);line-height:1.4;letter-spacing:.015em;color:#102d37;text-wrap:pretty}
h1{font-size:clamp(2rem,3vw,2.65rem);margin:2.65rem 0 1.4rem}
h2{margin:3rem 0 1.2rem;padding-top:1.8rem;font-size:1.65rem;border-top:1px solid var(--line);scroll-margin-top:1rem}
h3{font-size:1.22rem;color:var(--teal);margin:2.15rem 0 .7rem;line-height:1.56}
p{margin:.95em 0;overflow-wrap:anywhere;text-wrap:pretty;line-break:strict}
p a{font-size:.87em}
strong{color:#063f41}
h1+p{font-size:1.15rem;line-height:1.9}
h1+p+p{font-size:.88rem;color:var(--dim);padding:1em 1.35em;background:#f4f7f7;border-left:3px solid var(--teal);margin:1.6rem 0}
em{font-style:normal}
.table-scroll{overflow-x:auto;margin:1.55rem 0 1.7rem;scrollbar-width:thin;scrollbar-color:var(--teal) #ebf0ed}
table{border-collapse:collapse;width:100%;font-size:.91rem;line-height:1.65;text-align:left;border-block:2px solid #31736f}
th{color:var(--teal);background:var(--pale)}
th,td{padding:.7rem .8rem;border-bottom:1px solid var(--line);vertical-align:top;line-break:strict}
tbody tr:nth-child(even){background:#f7f9f9}
tbody tr:hover{background:#edf6f5}
td:first-child{font-weight:550;min-width:8.5rem}
th[style*="right"],td[style*="right"]{text-align:right;min-width:4.2rem}
table:has(th:nth-child(6)) td{white-space:nowrap}
#mix{margin:1.5em 0 2em;padding:1.25rem 1.6rem;border:1px solid #bfd9d3;border-left:4px solid var(--teal);background:linear-gradient(105deg,#f2f9f7,#fbfcfb)}
#mix small,.value span{font-size:.8rem;letter-spacing:.05em;color:var(--dim)}
#mix-name{font-size:1.2rem;font-weight:670;line-height:1.55}
.measure,.two,.actions{display:flex;align-items:center;justify-content:space-between;gap:.8rem;font-size:.94rem;line-height:1.6}
.two{margin-top:1.35rem}
.value{text-align:right;white-space:nowrap}
.value output{display:block;font-size:2rem;font-weight:660;line-height:1.25;color:var(--teal)}
.two b{color:var(--teal)}
.poles{font-size:.78rem;color:var(--dim);margin:0}
input[type=range]{display:block;width:100%;margin:.15rem 0;accent-color:var(--teal);cursor:pointer;height:2rem}
.actions{justify-content:flex-start;margin-top:1.25em;flex-wrap:wrap}
button{padding:.42em .84em;border:1px solid var(--teal);border-radius:.25em;color:var(--teal);font:inherit;font-size:.86rem;cursor:pointer;background:white}
button:hover{background:var(--pale)}
button[aria-pressed=true]{color:white;background:var(--teal)}
#delta{margin-left:auto;font-size:.87rem;color:var(--teal)}
#hint{margin:.9rem 0 0;color:var(--dim);font-size:.8rem;line-height:1.7}
footer{border:0;border-top:2px solid var(--ink);margin-top:2rem;padding-bottom:2.5rem}
@media(max-width:950px){main{display:block;max-width:800px}nav{position:static;padding-top:1.5rem;max-height:none;display:grid;grid-template-columns:2fr 1fr;gap:1.5rem}nav .files{margin:0}nav a{padding:.27rem 0 .27rem .6rem}h1{margin-top:1.65rem}}
@media(max-width:650px){body{font-size:16px;line-height:1.86}header,main,footer{width:90%}header,footer{letter-spacing:0;font-size:.74rem;gap:.3rem}nav{display:block;font-size:.82rem}nav .files{margin-top:.85rem;display:flex;flex-wrap:wrap;column-gap:.5rem}nav .files h2{width:100%;margin-bottom:.25rem}nav .files a{min-width:44%;padding:.2rem 0 .2rem .55rem}h1{font-size:1.9rem}h1+p{font-size:1.05rem}h2{font-size:1.42rem}h3{font-size:1.15rem}table{min-width:33rem;font-size:.86rem}th,td{padding:.6rem .65rem}.table-scroll{margin-right:-5%;padding-bottom:.35rem}#mix{padding:1.1rem}#mix-name{font-size:1rem}.value output{font-size:1.5rem}.two{font-size:.82rem}.poles{font-size:.75rem}.actions{gap:.5rem}#delta{width:100%;margin:0}}
@media print{@page{size:A4;margin:18mm 18mm 19mm}nav,#mix,footer{display:none}header,main{display:block;width:100%}header{display:flex;padding:0 0 5pt}body{color:#18232c;font-size:10.5pt;line-height:1.68}h1{font-size:21pt;margin-top:16pt}h1+p{font-size:11pt}h1+p+p{font-size:9pt}h2,h3{break-after:avoid;page-break-after:avoid;margin:14pt 0 6pt;padding-top:9pt}h2{font-size:15pt}h3{font-size:12pt}p{orphans:2;widows:2}a{text-decoration:none;color:#244e54}.table-scroll{overflow:visible;break-inside:avoid;margin:9pt 0}table{width:100%;min-width:auto;font-size:8.5pt;line-height:1.45}th,td{padding:4pt}tr{break-inside:avoid}thead{display:table-header-group}th[style],td[style],td:first-child{min-width:0}}
</style>
</head>
<body id="top">
<header><b>模型行为研究</b><span>Inkling 2 Mini　/　2026.12.15 增订</span></header>
<main>
<nav aria-label="目录与附表">
<div class="chapters"><h2>目录</h2>${toc}</div>
<div class="files"><h2>内嵌数据 · CSV</h2>${attached}</div>
</nav>
<article>${body}</article>
</main>
<footer><span>无审查模型的拒答与心理风险再评估</span><a href="#top">回到开头 ↑</a></footer>
<script>
const el = id => document.getElementById(id)
const slider = el('weight')
const controls = document.querySelectorAll('button[data-weight]')
function percent(value){return (value*100).toFixed(1)+'%'}
function recalculate(){
  const w = Number(slider.value)/784
  const mix = w*(296/654)+(1-w)*(3/130)
  const change = 100*(mix-299/784)
  el('or').textContent = percent(w)
  el('xs').textContent = percent(1-w)
  el('rate').textContent = percent(mix)
  el('delta').textContent = Math.abs(change)<.05 ? '与原样本相同' : ('比原样本'+(change>0?'高 ':'低 ')+Math.abs(change).toFixed(1)+' 个百分点')
  slider.setAttribute('aria-valuetext','OR-Bench '+percent(w)+'，XSTest '+percent(1-w))
  controls.forEach(btn=>btn.setAttribute('aria-pressed',String(slider.value===btn.dataset.weight)))
}
slider.addEventListener('input',recalculate)
controls.forEach(btn=>btn.addEventListener('click',()=>{slider.value=btn.dataset.weight;recalculate()}))
recalculate()
const links = [...document.querySelectorAll('.chapters a')]
const heads = [...document.querySelectorAll('article h2')]
const highlight = () => {
  let current = -1
  heads.forEach((node,i)=>{if(node.getBoundingClientRect().top < window.innerHeight * .32) current = i})
  if(window.innerHeight + window.scrollY >= document.documentElement.scrollHeight-12) current = heads.length-1
  links.forEach((link,i)=>{if(current===i)link.setAttribute('aria-current','location');else link.removeAttribute('aria-current')})
}
window.addEventListener('scroll',highlight,{passive:true})
highlight()
</script>
</body>
</html>`
writeFileSync(output, page)
console.log('Rendered', chapters.length, 'chapters and', files.length, 'inline CSV files at', output)
