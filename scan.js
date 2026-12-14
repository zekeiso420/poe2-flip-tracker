// Normalized currency panel. Coordinates point to the stack labels.
const slots = [];
['Orb of Transmutation','Orb of Augmentation','Regal Orb','Exalted Orb','Chaos Orb'].forEach((n,i)=>{
  [20,101,182].forEach((x,j)=>slots.push([x,34+90*i,['','Greater ','Perfect '][j]+n]));
});
slots.push([290,34,'Orb of Alchemy'],[380,34,'Vaal Orb'],[470,34,'Divine Orb'],
  [290,124,'Orb of Chance'],[380,124,'Orb of Annulment'],[470,124,''],
  [578,34,"Lesser Jeweller's Orb"],[659,34,"Greater Jeweller's Orb"],[740,34,"Perfect Jeweller's Orb"],
  [740,124,"Artificer's Orb"],[334,214,''],[424,214,''],
  [560,241,"Blacksmith's Whetstone"],[650,241,"Armourer's Scrap"],[740,241,"Arcanist's Etcher"],
  [650,331,"Glassblower's Bauble"],[740,331,"Gemcutter's Prism"],[740,448,'Scroll of Wisdom'],
  [245,565,'Transmutation Shard'],[335,565,'Regal Shard'],[425,565,'Chance Shard'],[515,565,"Artificer's Shard"]);
for(const y of [664,745]) for(let x=137;x<630;x+=81) slots.push([x,y,'']);

// Each row is a ten-bit mask of bright pixels. Match shape, not brightness.
const glyphs = [
 [240,504,908,780,774,774,774,774,774,774,780,908,504,0,0],
 [24,30,26,24,24,24,24,24,24,24,24,24,24,0,0],
 [124,230,198,448,192,192,96,96,48,24,12,510,510,0,0],
 [124,230,198,192,224,112,112,224,448,448,448,192,224,120,30],
 [192,224,224,240,208,216,204,204,198,1022,1022,192,192,192,192],
 [252,252,4,6,6,62,240,224,448,448,448,192,224,120,30],
 [480,1008,56,28,12,12,508,910,782,782,526,780,796,792,504],
 [510,510,192,192,96,96,96,48,48,24,24,12,12,14,6],
 [240,504,908,780,268,412,120,240,504,908,774,774,774,908,504],
 [240,472,908,782,782,782,782,780,1020,816,768,896,384,494,124]
];
function readStacks(data) {
  const bits = new Uint8Array(1024);
  for(let i=1;i<bits.length;i++) bits[i]=bits[i>>1]+(i&1);
  const white = new Uint8Array(822*831);
  for(let i=0;i<white.length;i++) white[i]=Math.min(data[i*4],data[i*4+1],data[i*4+2])>180;
  function digit(x,y,r) {
    let best={score:0};
    for(let dy=-r;dy<=r;dy++) for(let dx=-r;dx<=r;dx++){
      const rows=[];
      for(let j=0;j<15;j++){
        let row=0;
        for(let k=0;k<10;k++) row|=white[(y+j+dy)*822+x+k+dx]<<k;
        rows.push(row);
      }
      glyphs.forEach((g,d)=>{
        let hits=0,total=0;
        for(let j=0;j<15;j++){
          hits+=bits[rows[j]&g[j]];
          total+=bits[rows[j]|g[j]];
        }
        if(hits/total>best.score) best={score:hits/total,d,x:x+dx,y:y+dy};
      });
    }
    return best;
  }
  const results=[];
  for(const [x,y,name] of slots){
    let m=digit(x,y,5);
    if(m.score<.55 || !m.d) continue;
    let q=String(m.d);
    while(q.length<4){
      m=digit(m.x+(m.d===1?7:10),m.y,2);
      if(m.score<.58) break;
      q+=m.d;
    }
    results.push({x,y,name,q:Number(q)});
  }
  return results;
}

document.addEventListener('paste', e=>{
  const file=Array.from(e.clipboardData?.files||[]).find(f=>f.type.startsWith('image/'));
  if(file && tab==='inv' && $('#shot')){
    e.preventDefault();
    $('#shot').scanFile(file);
  }
});
function setupScan(){
  const input=$('#shot'), review=$('#review'), board=$('#preview'), list=$('#matches');
  const status=$('#scanStatus'), error=$('#scanError');
  const src=document.createElement('canvas');
  src.width=board.width=822;
  src.height=board.height=831;
  const ctx=src.getContext('2d'), view=board.getContext('2d');
  const labels=get('fixedSlots',{});
  let request=0;
  function draw(){
    view.drawImage(src,0,0);
    for(const row of list.children){
      view.strokeStyle=row.contains(document.activeElement)?'#fff':'#e8b249';
      view.lineWidth=3;
      view.strokeRect(row.slot.x-7,row.slot.y-7,70,70);
    }
  }
  function add(slot){
    const {x,y,name,q}=slot;
    const row=document.createElement('div');
    row.slot=slot;
    row.style='display:flex;align-items:center;gap:6px;margin-bottom:6px;flex-wrap:wrap';
    row.innerHTML='<canvas width="60" height="60"></canvas><input list="items" aria-label="Stack name" placeholder="Name or skip" style="flex:1;min-width:110px"><input type="number" min="1" step="1" required aria-label="Stack count" style="width:72px"><button class="x" title="Skip stack">×</button>';
    const [icon,n,count,skip]=row.children;
    icon.getContext('2d').drawImage(src,x-8,y-8,72,72,0,0,60,60);
    n.value=y<650 && slot.fixed ? labels[[x,y]]||name : name;
    count.value=q;
    skip.onclick=()=>{row.remove();draw()};
    row.onfocusin=draw;
    list.append(row);
    return n;
  }
  board.onclick=e=>{
    const rect=board.getBoundingClientRect();
    const x=(e.clientX-rect.left)*822/rect.width, y=(e.clientY-rect.top)*831/rect.height;
    const nearest=slots.find(([a,b])=>Math.abs(x-a-28)<39 && Math.abs(y-b-28)<39);
    if(!nearest) return;
    const [a,b,name]=nearest;
    const row=Array.from(list.children).find(r=>r.slot.x===a && r.slot.y===b);
    const field=row?row.children[1]:add({x:a,y:b,name,q:'',fixed:true});
    field.focus();
    draw();
  };
  input.onchange=()=>{if(input.files[0]) input.scanFile(input.files[0])};
  input.scanFile=async file=>{
    const id=++request;
    input.value='';
    status.textContent='Reading stack labels…';
    error.textContent='';
    review.hidden=true;
    try{
      const img=await createImageBitmap(file);
      if(id!==request || !input.isConnected){img.close();return}
      ctx.clearRect(0,0,822,831);
      ctx.drawImage(img,0,0,822,831);
      img.close();
      const found=readStacks(ctx.getImageData(0,0,822,831).data);
      list.replaceChildren();
      found.forEach(s=>add({...s,fixed:true}));
      draw();
      status.textContent=found.length+' stacks detected. Blank names are skipped. If outlines are off, crop again to the panel edges.';
      review.hidden=false;
      status.scrollIntoView({block:'nearest'});
    }catch{
      status.textContent='Could not read this image. Try a PNG screenshot.';
    }
  };
  $('#cancelScan').onclick=()=>invView();
  $('#applyScan').onclick=()=>{
    const totals=new Map(), learned={...labels};
    for(const row of list.children){
      const [,field,count]=row.children;
      const name=canon(field.value);
      if(!field.value.trim()) continue;
      if(!name || Object.hasOwn(Object.prototype,name) || !count.checkValidity() || !Number.isSafeInteger(count.valueAsNumber)){
        error.textContent='Check the highlighted row. Enter a currency and a positive whole number.';
        count.focus();return;
      }
      const sum=(totals.get(name)||0)+count.valueAsNumber;
      if(!Number.isSafeInteger(sum)){error.textContent='Total is too large.';return}
      totals.set(name,sum);
      const {x,y}=row.slot;
      if(y<650) learned[[x,y]]=name;
    }
    if(!totals.size){error.textContent='Name at least one stack to import.';return}
    put('fixedSlots',learned);
    put('inv',{...get('inv',{}),...Object.fromEntries(totals)});
    render();
    $('#scanStatus').textContent='Updated '+totals.size+' currency balances.';
  };
}
