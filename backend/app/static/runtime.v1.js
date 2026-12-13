"use strict";
const el = id => document.getElementById(id);
const d = JSON.parse(el("chart-data").textContent);
const palette = ["#007c80","#3566be","#cf6529","#8158a1","#667f38"];
const times = d.times.map(t => t.replace("T"," "));
const plot = el("plot");
const safe = x => String(x).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
let bars = false;
function draw(){
  const traces = [];
  const layout = {
    font:{family:"Segoe UI, Microsoft YaHei, sans-serif",color:"#395868",size:12},
    margin:{l:48,t:38,r:24,b:52},colorway:palette,hovermode:"closest",
    xaxis:{automargin:true},yaxis:{automargin:true,gridcolor:"#e2ecef",zerolinecolor:"#c8dadf"},
    legend:{orientation:"h",y:1.13},showlegend:d.series.length>1 && d.mode==="trend"
  };
  if(d.mode==="trend"){
    const a=+el("start").value, b=+el("end").value;
    const x=times.slice(a,b+1);
    for(const [i,s] of d.series.entries()){
      traces.push({x,y:s.y.slice(a,b+1),type:bars?"bar":"scatter",mode:"lines+markers",
        connectgaps:false,name:safe(s.name),line:bars?undefined:{width:2.5},
        marker:{color:palette[i%palette.length],size:6},hovertemplate:"%{x}<br>%{y}<extra>%{fullData.name}</extra>"});
    }
    layout.hovermode="x unified";
    layout.xaxis={type:"date",rangeslider:{visible:true,thickness:.12},nticks:6,gridcolor:"#eff4f5"};
    const half=d.grain==="day"?43200000:d.grain==="month"?1296000000:1800000;
    const center=i=>Date.parse(times[i].replace(" ","T")+"Z");
    function boundary(i,dir){
      if(d.hourly.length && dir===1)return Date.parse(d.hourly[i].Until+"Z");
      if(d.hourly.length)return center(i);
      return times[i+dir]?(center(i)+center(i+dir))/2:center(i)+dir*half;
    }
    // Plotly interprets numeric date coordinates in the browser timezone. Keep all
    // coordinates as plant wall-clock strings, including the ranges and mark bands.
    const wall=ms=>new Date(ms).toISOString().slice(0,23).replace("T"," ");
    layout.xaxis.range=[wall(boundary(a,-1)),wall(boundary(b,1))];
    layout.xaxis.tickformat="%H:%M\n%m-%d";
    if(["day","month"].includes(d.grain))layout.xaxis.tickformat="%Y-%m-%d";
    const gaps=[];
    for(const i of d.gaps.filter(i=>i>=a&&i<=b)){
      const last=gaps[gaps.length-1];
      if(last && last.end===i-1)last.end=i;
      else gaps.push({start:i,end:i});
    }
    layout.shapes=gaps.map(g=>({type:"rect",xref:"x",yref:"paper",x0:wall(boundary(g.start,-1)),x1:wall(boundary(g.end,1)),y0:0,y1:1,fillcolor:"#ffedd5",line:{width:0},layer:"below"}));
    if(gaps.length<=15)layout.annotations=gaps.map(g=>({x:wall((boundary(g.start,-1)+boundary(g.end,1))/2),y:.93,yref:"paper",text:"缺测 "+(g.end-g.start+1)+" 段",showarrow:false,font:{size:11,color:"#964409"}}));
  }else if(d.mode==="ranking"){
    const i=+el("rank").value;
    el("stamp").value=times[i]||"整个区间";
    const rows=d.series.filter(s=>s.y[i]!=null).sort((a,b)=>b.y[i]-a.y[i]).slice(0,d.top).reverse();
    traces.push({type:"bar",orientation:"h",y:rows.map(s=>safe(s.name)),x:rows.map(s=>s.y[i]),text:rows.map(s=>String(s.y[i])),textposition:"auto"});
    layout.yaxis.type="category";
    if(!rows.length)layout.annotations=[{x:.5,y:.5,xref:"paper",yref:"paper",text:"缺测",showarrow:false}];
  }else{
    const x=d.series.map(s=>safe(s.name)), y=d.series.map(s=>s.y[0]);
    const total=y.reduce((a,b)=>a+b,0);let sum=0;
    traces.push({type:"bar",x,y,name:safe(d.metric)},{type:"scatter",x,y:y.map(v=>(sum+=v)/total),yaxis:"y2",mode:"lines+markers",line:{color:"#ce622b"},name:"累计占比"});
    layout.showlegend=true;
    layout.yaxis2={overlaying:"y",side:"right",range:[0,1.05],tickformat:".0%",showgrid:false,automargin:true};
  }
  Plotly.react(plot,traces,layout,{responsive:true,displaylogo:false,displayModeBar:false,scrollZoom:false});
}
if(d.mode==="trend"){
  for(const id of ["start","end"]){
    times.forEach((t,i)=>el(id).add(new Option(t.slice(0,16),i)));
    el(id).onchange=()=>{if(+el("start").value>+el("end").value)el(id==="start"?"end":"start").value=el(id).value;draw()};
  }
  el("end").value=times.length-1;
  el("reset").onclick=()=>{el("start").value=0;el("end").value=times.length-1;draw()};
  for(const id of ["line","bar"])el(id).onclick=()=>{
    bars=id==="bar";
    el("bar").setAttribute("aria-pressed",bars);el("line").setAttribute("aria-pressed",!bars);draw();
  };
}
if(el("rank"))el("rank").oninput=draw;
draw();
new ResizeObserver(()=>parent.postMessage({type:"iframe:height",height:document.body.offsetHeight},"*")).observe(document.body);
