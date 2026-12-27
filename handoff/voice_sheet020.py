"""Create a self-contained, offline scorecard for the non-executing name test."""

import argparse
import csv
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "docs" / "VOICE-CHECK-020.tsv"

PAGE = r"""<!doctype html>
<html lang="ru"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AKI 0.2.0 · Проверка имени</title>
<style>
*{box-sizing:border-box}body{color-scheme:dark;background:#100e15;color:#f7eff5;margin:0;font:16px/1.5 "Segoe UI",sans-serif}
main{width:min(100% - 32px,900px);margin:30px auto}header,.line,footer,.tabs{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header,footer,.line{justify-content:space-between}header strong{letter-spacing:.19em;font-size:19px}small,.dim,summary{color:#c2b5c7}
h1{font-size:clamp(24px,4vw,32px);margin:16px 0 5px}p{margin:6px 0 18px}button{background:#26212e;color:inherit;border:1px solid #44394c;padding:10px 15px;border-radius:11px;cursor:pointer;font:inherit}
button:hover{border-color:#fa9dbf}button:focus-visible,summary:focus-visible,input:focus{outline:2px solid #ffb0ce;outline-offset:2px}
button[aria-pressed=true],#save{background:#f6abc7;color:#25151f;border-color:#f6abc7;font-weight:600}
article{position:relative;overflow:hidden;border:1px solid #433344;border-radius:21px;background:linear-gradient(112deg,#241923,#17151e);padding:21px 25px}
article svg{position:absolute;top:0;right:0;width:44%;height:100%;opacity:.35;pointer-events:none}
article b{font-weight:600;font-size:clamp(23px,4vw,34px);display:block;position:relative;margin:13px 0;text-wrap:balance}
.pink{color:#ffb2cf}.tag{letter-spacing:.09em;text-transform:uppercase;font-size:13px;font-weight:600}
progress{appearance:none;border:none;display:block;background:#3c3140;height:4px;width:100%;margin:10px 0 14px}
progress::-webkit-progress-bar{background:#3c3140}progress::-webkit-progress-value{background:#efa0c1}
progress::-moz-progress-bar{background:#efa0c1}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:9px;margin:12px 0}
.grid button{text-align:left;padding:11px 16px}.grid small{display:block;font:12px/1.65 Consolas,monospace}
.grid button[aria-pressed=true] small{color:#51303d}
input{max-width:86px;padding:9px;border-radius:9px;background:#120f17;color:inherit;border:1px solid #715466;font:inherit}
nav{display:flex;gap:6px;flex-wrap:wrap}#answer{margin:8px 0;color:#ffbad4;min-height:1.5em}
dl{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}dl div{flex:1 1 145px;border-top:1px solid #46394d;padding-top:9px}
dt{font-size:14px;color:#c2b5c7}dd{margin:1px 0;font-size:21px;font-variant-numeric:tabular-nums}
summary{cursor:pointer}details{margin:16px 0}#map{display:grid;grid-template-columns:repeat(9,1fr);gap:5px;margin-top:10px}
#map button{padding:6px 0;font-size:14px}#map .done{color:#bde8d4}#map .miss{color:#ffb1bc}#map [aria-current]{border-color:#f6abc7}
footer{border-top:1px solid #46394d;padding:16px 0}footer small{flex:1 1 260px}
@media(max-width:620px){main{margin:14px auto}.grid{grid-template-columns:repeat(2,1fr)}.grid button{padding:9px;font-size:14px}
article{padding:16px}button{font-size:14px;padding:9px}.grid small{font-size:11px}article svg{opacity:.2}}
</style>
<main>
<header><strong class="pink">AKI <small>0.2.0</small></strong>
<div class="tabs"><button id="quiet">Тишина</button><button id="noise">Умеренный шум</button></div></header>
<h1>Проверка имени</h1>
<p class="dim">В AKI отключите фон и «Окей». Перед каждой фразой нажимайте <strong>«Проверить имя»</strong> в разделе «Голос». Используйте только этот режим, чтобы команды не выполнялись.</p>
<div class="line"><span id="number" class="tag"></span><span id="count" class="dim"></span></div>
<progress id="bar" max="54" value="0" aria-label="Заполнено"></progress>
<article>
<svg viewBox="0 0 320 150" aria-hidden="true" preserveAspectRatio="none"><g fill="none" stroke="#ed94bb">
__RIBBON__
</g></svg>
<span class="pink tag" id="how"></span>
<b id="phrase" aria-live="polite"></b>
<label>Сходство <input id="score" inputmode="decimal" autocomplete="off" placeholder="0,83" maxlength="5"></label>
<small>если показано</small>
</article>
<p id="answer" role="status"></p>
<div class="grid" id="options" aria-label="Результат проверки"></div>
<div class="line"><nav><button id="prev">← Назад</button><button id="next">Далее →</button></nav>
<button id="clear">Снять отметку</button></div>
<dl><div><dt>Имя принято</dt><dd id="recall"></dd></div><div><dt>Пропуски</dt><dd id="miss"></dd></div>
<div><dt>Ложные срабатывания</dt><dd id="false"></dd></div><div><dt>Только по звуку</dt><dd id="candidate"></dd></div></dl>
<details><summary>Перейти к фразе</summary><div id="map"></div></details>
<details><summary>Как читать результат</summary>
<p>Выбирайте итоговое сообщение. При обрыве входа, отсутствии сигнала или ошибке модели сначала проверьте микрофон и повторите попытку. Если при исправном входе помощник не услышал произнесённую фразу, отметьте «Нет речи». При ответе «Окей» проверьте настройки и повторите фразу.</p>
<p>Засчитывается только WAKE_FOUND. Акустическое совпадение без уверенного текста отмечено отдельно и не считается приёмом. Проценты рассчитаны по заполненным примерам. В полной серии есть 20 обращений и 34 фразы без имени. Один пропуск меняет итог на 5 процентных пунктов. Этого мало для подтверждения точности 98%.</p>
<p>Для каждого условия сохраняйте отдельную таблицу. Для повторной загрузки используйте исходный файл TSV, созданный здесь. После закрытия вкладки несохранённые данные исчезнут.</p>
</details>
<footer><small>Лист не обращается к микрофону или сети. Записи и расшифровки не нужны.</small>
<button id="saved" hidden>Файл сохранён</button><button id="load">Загрузить TSV</button><input hidden id="file" type="file" accept=".tsv"><button id="save">Сохранить серию</button></footer>
</main>
<script>
"use strict";
const [columns,...rows]=__SHEET__;
const by=id=>document.getElementById(id);
const modes=["тишина","умеренный шум"];
const labels={
 WAKE_FOUND:"Имя распознано",WAKE_CANDIDATE:"Совпадение по звуку",WAKE_UNCLEAR:"Неуверенно",
 WAKE_MISS:"Имя не найдено",WAKE_EMPTY:"Нет слов",NO_SPEECH:"Нет речи"
};
const series=modes.map(()=>rows.map(()=>({code:"",score:""})));
let mode=0,index=0;
const cursors=[0,0];
const dirty=[false,false];
const pending=[false,false];
function changed(){
 dirty[mode]=true;pending[mode]=false;by("saved").hidden=true;
}
const found=row=>row.code==="WAKE_FOUND";
function rate(n,total){
 return total ? n+" / "+total+" · "+(100*n/total).toLocaleString("ru-RU",{maximumFractionDigits:1})+"%" : "—";
}
function show(note=""){
 const list=series[mode],item=list[index],filled=list.filter(r=>r.code).length;
 by("quiet").setAttribute("aria-pressed",mode===0);
 by("noise").setAttribute("aria-pressed",mode===1);
 by("number").textContent="Фраза "+(index+1)+" из "+rows.length;
 by("count").textContent="Заполнено "+filled+" / "+rows.length;
 by("bar").value=filled;
 by("how").textContent=rows[index][3]==="обычно"?"Обычным голосом":"Скажите "+rows[index][3];
 by("phrase").textContent="«"+rows[index][1]+"»";
 by("score").value=item.score;
 by("answer").textContent=note || (item.code ? "Отмечено · "+labels[item.code] : "Выберите итог проверки в AKI");
 for (const b of by("options").children) b.setAttribute("aria-pressed",item.code===b.id);
 const group=value=>list.filter((r,i)=>r.code && rows[i][2]===value);
 const yes=group("1"),no=group("0"),hits=yes.filter(found).length;
 by("recall").textContent=rate(hits,yes.length);
 by("miss").textContent=rate(yes.length-hits,yes.length);
 by("false").textContent=rate(no.filter(found).length,no.length);
 by("candidate").textContent=filled ? list.filter(r=>r.code==="WAKE_CANDIDATE").length+" / "+filled : "—";
 [...by("map").children].forEach((b,i)=>{
  const r=list[i];
  b.className=!r.code?"":found(r)===(rows[i][2]==="1")?"done":"miss";
  b.title=r.code ? labels[r.code] : "Без отметки";
  b.textContent=(i+1)+(r.code?(b.className==="done"?" ✓":" !"):"");
  if(index===i)b.setAttribute("aria-current","step");else b.removeAttribute("aria-current");
 });
 by("quiet").textContent=dirty[0]?"Тишина •":"Тишина";
 by("noise").textContent=dirty[1]?"Умеренный шум •":"Умеренный шум";
 by("saved").hidden=!pending[mode];
 by("save").textContent=dirty[mode]?"Сохранить серию •":"Сохранить серию";
}
function valid(score){return !score || /^(?:0(?:[.,]\d{1,3})?|1(?:[.,]0{1,3})?)$/.test(score)}
function commit(){
 const value=by("score").value.trim();
 if(!valid(value)){by("answer").textContent="Введите сходство от 0 до 1 или оставьте поле пустым.";by("score").focus();return false}
 const item=series[mode][index];
 if(item.score!==value)changed();
 item.score=value;
 return true;
}
function go(i){if(commit()){index=(i+rows.length)%rows.length;show()}}
function change(m){if(commit()){cursors[mode]=index;mode=m;index=cursors[mode];show()}}
function firstBlank(list,from){
 for(let j=1;j<=list.length;j++){
  const i=(from+j)%list.length;
  if(!list[i].code)return i;
 }
 return -1;
}
for(const [code,title] of Object.entries(labels)){
 const b=document.createElement("button"),small=document.createElement("small");
 b.id=code;b.textContent=title;small.textContent=code;b.append(small);
 b.onclick=()=>{
  if(!commit())return;
  const list=series[mode];
  list[index].code=code;changed();
  const next=firstBlank(list,index);
  if(next<0){show("Серия заполнена. Сохраните таблицу.");return}
  index=next;show();
 };
 by("options").append(b);
}
rows.forEach((_,i)=>{
 const b=document.createElement("button");
 b.onclick=()=>go(i);by("map").append(b);
});
by("score").oninput=changed;
by("quiet").onclick=()=>change(0);by("noise").onclick=()=>change(1);
by("prev").onclick=()=>go(index-1);by("next").onclick=()=>go(index+1);
by("clear").onclick=()=>{series[mode][index]={code:"",score:""};changed();show()};
by("save").onclick=()=>{
 if(!commit())return;
 const data=rows.map((row,i)=>{
  const r=series[mode][i];
  return [...row.slice(0,4),modes[mode],r.score||"—",r.code||"—",r.code?String(+found(r)):"—","—"];
 });
 const text=[columns,...data].map(row=>row.join("\t")).join("\r\n")+"\r\n";
 const a=document.createElement("a");
 a.href=URL.createObjectURL(new Blob(["\ufeff",text],{type:"text/tab-separated-values;charset=utf-8"}));
 a.download="AKI-"+(mode?"noise":"quiet")+".tsv";a.click();
 setTimeout(()=>URL.revokeObjectURL(a.href),30000);
 pending[mode]=true;show("Проверьте загрузки и нажмите «Файл сохранён», когда увидите там таблицу.");
};
by("saved").onclick=()=>{
 if(!pending[mode])return;
 pending[mode]=false;dirty[mode]=false;show("Сохранение подтверждено.");
};
by("load").onclick=()=>by("file").click();
by("file").onchange=async e=>{
 const file=e.target.files[0];e.target.value="";
 if(!file)return;
 try{
  if(file.size>65536)throw Error();
  const lines=(await file.text()).replace(/^\uFEFF/,"").trimEnd().split(/\r?\n/);
  if(lines.shift()!==columns.join("\t")||lines.length!==rows.length)throw Error();
  const m=modes.indexOf(lines[0].split("\t")[4]);
  if(m<0)throw Error();
  const list=lines.map((line,i)=>{
   const fields=line.split("\t");
   if(fields.length!==9||rows[i].slice(0,4).some((x,j)=>fields[j]!==x)||fields[4]!==modes[m])throw Error();
   const code=fields[6]==="—"?"":fields[6],score=fields[5]==="—"?"":fields[5];
   if((code&&!Object.hasOwn(labels,code))||!valid(score)||fields[8]!=="—")throw Error();
   if(fields[7] !== (code?String(+(code==="WAKE_FOUND")):"—"))throw Error();
   return {code,score};
  });
  if(!commit())return;
  if((dirty[m]||series[m].some(r=>r.code||r.score))&&!confirm("Заменить текущую серию «"+modes[m]+"» данными из файла?")){
   show("Загрузка отменена. Текущие отметки сохранены на странице.");return;
  }
  cursors[mode]=index;mode=m;series[m]=list;dirty[m]=false;pending[m]=false;
  index=Math.max(0,firstBlank(list,-1));show("Таблица загружена.");
 }catch{by("answer").textContent="Не удалось прочитать таблицу. Выберите TSV, сохранённый этим листом."}
};
window.addEventListener("beforeunload",e=>{if(dirty.some(Boolean)){e.preventDefault();e.returnValue=true}});
show();
</script></html>
"""


def build(path):
    with SOURCE.open(encoding="utf-8-sig", newline="") as source:
        sheet = list(csv.reader(source, delimiter="\t"))
    assert len(sheet) == 55 and all(len(row) == 9 for row in sheet)
    assert [row[2] for row in sheet[1:]] == ["1"] * 20 + ["0"] * 34
    data = json.dumps(sheet, ensure_ascii=False).replace("<", r"\u003c")
    ribbon = "\n".join(
        f'<path d="M0 85 C90 {i * 9} 155 {182 - i * 4} 200 74 S300 {i * 9} 340 90"/>'
        for i in range(13)
    )
    path.write_text(
        PAGE.replace("__SHEET__", data).replace("__RIBBON__", ribbon), encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
