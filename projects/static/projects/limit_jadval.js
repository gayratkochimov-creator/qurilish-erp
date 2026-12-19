// Limit jadvali — asosiy skript. Sahifadagi window.LJ_CFG (shablon qiymatlari) dan o'qiydi.
// Statik fayl — brauzer keshlaydi; versiya ?v=<commit> bilan yangilanadi. (2026-10-16 — tezlik)
(function(){
  var C = window.LJ_CFG;
  var TARIX_URL = C.TARIX_URL || '';
  var YIG_KALIT = C.YIG_KALIT || '', YIG_BOSQICH = C.YIG_BOSQICH || '';   // blok +/− holati (2026-12-08)
  var TF_URL = C.TF_URL || '';   // 📋 qator ichi — darhol saqlash (faqat amaldagi limit ko'rinishida)
  var TF_QULF = !!C.TF_QULF;   // tasdiqlangan qator 📋 — o'zgartirib bo'lmaydi (2026-12-19)
  var TF_MAX = 1000;              // qator ichidagi yozuvlar chegarasi (serverda ham TF_MAX)
  var CAN_EDIT = C.CAN_EDIT;
  var WK_FAQAT_EGASI = !!C.WK_FAQAT_EGASI;   // proverchik — faqat o'z bosqichidagi haftani tahrirlaydi (2026-12-05)
  var ADMIN_RAW = C.ADMIN_RAW;
  var ADM_TOGRI = C.ADM_TOGRI;
  var PROV_BOSQICH = !!C.PROV_BOSQICH;
  var IS_ADM = C.IS_ADM;
  var LIM_EDIT = C.LIM_EDIT;
  var TAKLIF = C.TAKLIF;
  var TAKLIF_EDIT = C.TAKLIF_EDIT;
  var TAKLIF_TOKEN = C.TAKLIF_TOKEN;
  var QORALAMA_BOR = C.QORALAMA_BOR;
  var PAKET_REJIM = !!C.PAKET_REJIM, WK_QOSH = C.WK_QOSH || '';     // haftalik umumiy limit bilan BIRGA yuboriladi (2026-12-10)
  var paketYub = false;                  // «▶ Занжирга юбориш» (qoralama) — limit + haftalik birga
  var LIM_QOSH = C.LIM_QOSH;
  var TAKLIF_QULF = C.TAKLIF_QULF;
  var TAKLIF_HAJM = !!C.TAKLIF_HAJM;   // proverchik: narx + HAJM (2026-12-05)
  var TAKLIF_NOM = !!C.TAKLIF_NOM;     // snabjeniye: narx + NOM (2026-11-27)
  var TAKLIF_NARX = !!C.TAKLIF_NARX;   // taklifda FAQAT NARX tahriri (ta'minotchi/direktor/proverchik)
  var LIM_QATOR = !!C.LIM_QATOR, QATOR_RUXSAT = (C.QATOR_RUXSAT || []).map(String), QR_ADMIN = !!C.QR_ADMIN, QR_URL_TMPL = C.QR_URL_TMPL || '';
  function qatorRuxsat(tr){ return QATOR_RUXSAT.indexOf(String(tr.dataset.id||'')) >= 0; }
  function qrToggle(id){
    if (typeof taklifDirty !== 'undefined' && taklifDirty && !confirm('Сақланмаган ўзгаришлар бор — улар йўқолади. Давом этилсинми?')) return;
    var f = document.createElement('form'); f.method = 'post'; f.action = QR_URL_TMPL.replace('123456789', id) + (C.TAKLIF ? '?korinish=taklif' : '');
    f.innerHTML = '<input type="hidden" name="csrfmiddlewaretoken" value="'+C.CSRF_T+'">';
    document.body.appendChild(f); f.submit();
  }
  var AVANS_KORSAT = false;   // 2026-10-24 foydalanuvchi: avans qismi HOZIRCHA kerak emas (kod qoldi, tugma yashirin)
  var QAYTAR_TMPL = C.QAYTAR_TMPL;
  var EXPORT_URL = C.EXPORT_URL;
  var WK_ACT_TMPL = C.WK_ACT_TMPL;
  var CSRF_T = C.CSRF_T;
  var WK_DIR_ACTOR = C.WK_DIR_ACTOR;
  var WK_SNAB_ACTOR = C.WK_SNAB_ACTOR;
  var WK_PROV_ACTOR = C.WK_PROV_ACTOR;
  var DRAFT_ID = C.DRAFT_ID;
  var WK_TOKEN = C.WK_TOKEN || '';
  var LIM_TOKEN = C.LIM_TOKEN || '';
  var HAFTA = JSON.parse(document.getElementById('haftaJson').textContent);
  var AV_FAKT = (function(){ try { return JSON.parse(document.getElementById('avfaktJson').textContent); } catch(e){ return {blok:{}, qator:{}}; } })();
  // Умумийni ZANJIRNING HAR BIR ishtirokchisi (PTO/snab/direktor/admin) shu
  // jadvalda tahrirlaydi — admin to'g'ridan, qolganlarda zanjirga so'rov ketadi
  // Zanjirdagi TAKLIF ko'rinishi: bosqich egasi taklif qatorlarini shu jadvalda
  // to'liq tahrirlaydi (avval alohida forma edi) — bloklar yangiBloklar mexanizmida
  // Qulfdagi limitga YANGI blok/qator qo'shish (zanjir orqali) — mavjud qatorlar o'zgarmaydi
  // Qoralama tahririda qulf: asl (mavjud) qatorlar faqat o'qiladi
  var BLOK_EDIT = LIM_EDIT || TAKLIF_EDIT || LIM_QOSH;   // blok/qator qo'shish-o'chirish huquqi
  var taklifDirty = false;                   // saqlanmagan taklif tahriri bor
  var yuborilmoqda = false;                  // forma ketayotganda avtosaqlash yozmasin
  // Haftalik bosqich egasi uchun jadvalning o'zida amal formasi (oldinga / orqaga)
  function wkForma(id, action, label, rang, sababKerak){
    var f = '<form method="post" action="'+WK_ACT_TMPL.replace('123456789', id)+'" class="'+(sababKerak?'wk-sabab-f':'')+'" style="margin:0; display:inline-flex; gap:5px; align-items:center;">'+
      '<input type="hidden" name="csrfmiddlewaretoken" value="'+CSRF_T+'"><input type="hidden" name="next" value="jadval"><input type="hidden" name="action" value="'+action+'">'+
      (sababKerak ? '<input type="text" name="reject_note" placeholder="сабаб (ихтиёрий)..." style="padding:3px 6px; border:1px solid #c8ccd0; border-radius:4px; font-size:12px; width:140px;">' : '')+
      '<button type="submit" style="border:none; border-radius:5px; background:'+rang+'; color:#fff; padding:4px 13px; font-weight:700; font-size:12px; cursor:pointer;">'+label+'</button></form>';
    return f;
  }
  // Sabab majburiy (orqaga qaytarish formalari)
  document.addEventListener('submit', function(e){
    var f = e.target;
    if (f.classList && f.classList.contains('wk-sabab-f')){
      var s2 = f.querySelector('[name=reject_note]');
      /* сабаб ихтиёрий (2026-11-27) */
    }
  });
  var yangiBloklar = [];   // admin qo'shgan yangi limit bloklari (saqlanmagan)
  if (TAKLIF_EDIT){
    try { yangiBloklar = JSON.parse(document.getElementById('taklifJson').textContent) || []; } catch(e){}
    // serverdan kelgan (saqlangan) taklif qatorlari — proverchik ✕ ularni Умумийдан o'chirmaydi
    yangiBloklar.forEach(function(b){ (b.rows||[]).forEach(function(x){ x.srv = true; }); });
    // Serverdan kelgan (zanjirdagi taklif) bloklar — MAVJUD bloklar: ular qayta nomlanmaydi
    yangiBloklar.forEach(function(b){ b.srv = 1; });
    // Asl holat izi — qator tahrirlansa «ўзгарган» bo'lib yashirin rejimda ham ko'rinib qoladi
    yangiBloklar.forEach(function(b){ (b.rows||[]).forEach(function(x){ x._o = farqIz(x); x._tf0 = JSON.stringify(x.tf || []); }); });
  }
  // Qator ostida: kim o'zgartirgan va izohi (server LimitTaklifTarix) — izoh bo'lmasa ism
  function oizHtml(x){
    return (x.oiz || []).map(function(o){
      return '<div class="oiz">✎ <b>' + esc(o.izoh || o.kim) + '</b> <span class="oiz-m">· ' + esc(o.bosqich) +
             (o.izoh ? ' · ' + esc(o.kim) : '') + ' · ' + esc(o.tafsil) + '</span></div>';
    }).join('');
  }
  function farqIz(x){ return [x.name||'', x.unit||'', x.kind||'material', +(x.vol||0), +(x.price||0)].join('|'); }
  var ybSubs = [];         // yangi/taklif bloklarining «Блок якуни» qatorlari
  // Mavjud limit qatorlari/bloklarining TAHRIR holati (LIM_EDIT): id -> {...}, bolim0 -> {bolim, masul}
  var limRows = {}, limBloklar = {};
  function limRow(tr){
    var id = tr.dataset.id;
    return limRows[id] || (limRows[id] = { name:tr.dataset.name, unit:tr.dataset.unit, kind:tr.dataset.kind||'material',
      izoh:tr.dataset.izoh||'', vol:pf(tr.dataset.vol), price:pf(tr.dataset.price),
      bq:pf(tr.dataset.bq), bs:pf(tr.dataset.bs), del:false });
  }
  function limBlok(bolim0){
    var b = document.querySelector('#ljBody tr.block[data-bolim="'+CSS.escape(bolim0)+'"]');
    return limBloklar[bolim0] || (limBloklar[bolim0] = { bolim:bolim0, masul:(b ? b.dataset.masul : '')||'' });
  }
  // Блокча: бўлим номининг давоми — «1-блок › Майда» (сервер ҳам шундай сақлайди)
  var BLOKCHA = ' › ';
  function blokOta(b){ return String(b||'').split('›')[0].trim(); }
  function blokBola(b){ b = String(b||''); var i = b.indexOf('›'); return i > -1 ? b.slice(i+1).trim() : ''; }
  function blokchami(b){ return String(b||'').indexOf('›') > -1; }
  // ТАКРОРЛАНГАН ЯНГИ блок/блокча (2026-12-01, фойдаланувчи: «янги блок ва блокча такрорланса битта деб
  // дастур ҳисобламасин»): номи бор блок(ча) билан бир хил бўлса «(2)», «(3)» қўшилади — алоҳида қолади
  function bkKey(b){ return String(b||'').split('›').map(function(q){ return q.replace(/\s+/g,' ').trim(); })
                       .filter(Boolean).join(' › ').toLowerCase(); }
  function yangiNomlarNoyob(){
    var band = {}, ota = null, ozg = false;
    if (!TAKLIF_EDIT) document.querySelectorAll('#ljBody tr.block[data-bolim]').forEach(function(tr){
      if (tr.dataset.bi !== undefined) return;
      band[bkKey(tr.dataset.bolim)] = 1;
      band[bkKey(limBlok(tr.dataset.bolim).bolim)] = 1;
    });
    // Zanjirdagi taklifning o'z bloklari band (ular serverda alohida guruh — «1-блок»/«1-Блок» ham)
    yangiBloklar.forEach(function(blk){ if (blk.srv && blk.ichida === undefined) band[bkKey(blk.bolim)] = 1; });
    yangiBloklar.forEach(function(blk){
      if (blk.ichida !== undefined || blk.srv) return; // mavjud blok ichidagi / serverdan kelgan — tegilmaydi
      var nom = String(blk.bolim||'').trim();
      if (!bkKey(nom)) return;
      var s = nom, n = 1;
      if (blokchami(nom)){
        var o = blokOta(nom), ich = blokBola(nom);
        if (ota && ota.keyin === blk.keyin && bkKey(o) === bkKey(ota.asl)) o = ota.yangi;   // ota blok qayta nomlangan
        s = o + BLOKCHA + ich;
        while (band[bkKey(s)]){ n++; s = o + BLOKCHA + ich + ' (' + n + ')'; }
      } else {
        while (band[bkKey(s)]){ n++; s = nom + ' (' + n + ')'; }
        ota = { asl: nom, yangi: s, keyin: blk.keyin };
      }
      band[bkKey(s)] = 1;
      if (s !== nom){ blk.bolim = s; ozg = true; }
    });
    if (ozg){ taklifDirty = true; chizYangiBloklar(); hisobla(); }
    return ozg;
  }
  // Тасдиқланган лимитга қўшимча: янги/ўзгарган қатор — «farq»; ўзгармаганлар ва фақат шулардан иборат
  // блок (сарлавҳа, якун, «+ Қатор») — «farq-yoq» (яшириш CSS'да, .farq-faqat ёқилганда)
  function farqBelgila(){
    if (!C.FARQ_REJIM) return;
    var blk = [], bor = false, yash = 0, kor = 0, oldingi = false;
    function yop(){ blk.forEach(function(t){ t.classList.toggle('farq-yoq', !bor); }); blk = []; bor = false; }
    ['ljBody', 'yangiBody'].forEach(function(id){
      var tb = document.getElementById(id); if (!tb) return;
      Array.prototype.forEach.call(tb.rows, function(tr){
        var c = tr.classList;
        if (c.contains('block') || c.contains('exhdr') || c.contains('pblock')){ yop(); blk.push(tr); return; }
        if (c.contains('subtotal') || c.contains('yb-addrow') || c.contains('lim-addrow')){ blk.push(tr); return; }
        var f, hf = false;   // hf — tanlangan haftada so'ralgan: o'zgarmagan bo'lsa ham yashirilmaydi (2026-12-04)
        if (c.contains('split')) f = oldingi;
        else if (c.contains('ish')){
          f = c.contains('farq');
          var rw = rowWeek(tr); hf = rw.q > 0.0001 || Math.abs(rw.s) > 0.0001;
        }
        else if (c.contains('avans')){ c.toggle('farq-yoq', true); return; }   // avans — farq rejimida kerak emas (foydalanuvchi)
        else if (c.contains('extra') && !tr._ybx){ f = false; hf = true; }   // limitda yo'q, haftada so'ralgan
        else if (c.contains('extra') && tr._ybx){
          var x = tr._ybx;
          var yangi = !x.asl || x.ozg === 'yangi';
          f = yangi || !!x.ozg || (x._o !== undefined && farqIz(x) !== x._o);
          // Админ тасдиқлагунча: янги — яшил, ўзгаргани — сариқ
          c.toggle('q-yangi', yangi); c.toggle('q-ozg', f && !yangi);
          var qb = tr.querySelector('.q-belgi');
          if (qb) qb.textContent = yangi ? 'янги' : (f ? 'ўзгарди' : '');
          hf = (x.wq || 0) > 0;
        } else return;
        if (!c.contains('split')){ if (f) kor++; else if (!hf) yash++; }
        oldingi = f || hf;
        c.toggle('farq-yoq', !(f || hf));
        if (f || hf) bor = true;
      });
      yop();
    });
    otaGuruhlar().forEach(function(g){
      var yoq = !g.bloklar.some(function(b){ return !b.classList.contains('farq-yoq'); });
      g.p.classList.toggle('farq-yoq', yoq); if (g.s) g.s.classList.toggle('farq-yoq', yoq);
    });
    var wrp = document.getElementById('jadvalWrap'), on = wrp && wrp.classList.contains('farq-faqat');
    if (wrp) wrp.classList.toggle('farq-nol', kor === 0);
    var n = document.getElementById('farqYashN'); if (n) n.textContent = yash;
    var b = document.getElementById('btnFarq');
    if (b) b.textContent = on ? ('Ҳаммасини кўрсатиш (' + yash + ' та яширин)') : ('Фақат янгилари (' + kor + ')');
  }
  // Асосий блок гуруҳлари: [pblock, [блок сарлавҳалари], psubtotal] — кўриниш/чоп учун
  function otaGuruhlar(){
    var out = [];
    document.querySelectorAll('#ljBody tr.pblock').forEach(function(pb){
      var bl = [], t = pb.nextElementSibling;
      while (t && !t.classList.contains('psubtotal') && !t.classList.contains('pblock')){
        if (t.classList.contains('block')) bl.push(t);
        t = t.nextElementSibling;
      }
      out.push({ p:pb, bloklar:bl, s:(t && t.classList.contains('psubtotal')) ? t : null });
    });
    return out;
  }
  function blkBolim(blk){ return blk.ichida !== undefined ? limBlok(blk.ichida).bolim : (blk.bolim||''); }
  function blkMasul(blk){ return blk.ichida !== undefined ? limBlok(blk.ichida).masul : (blk.masul||''); }
  var KSEL = '<select class="ksel lim-k"><option value="material">Материал</option><option value="labor">Иш ҳақи</option><option value="machinery">Машина части</option><option value="other">Кўзда тутилмаган</option></select>';
  var STATUS_NOMI = { dir:"Директор тасдиғида", submitted:"Админ тасдиғида", approved:"Тасдиқланган", draft:"Қоралама" };
  var sel = DRAFT_ID !== null ? ('w'+DRAFT_ID)
            : (WK_FAQAT_EGASI ? ('w' + (HAFTA.filter(function(h){ return h.egasi; })[0] || HAFTA[HAFTA.length-1] || {id:''}).id)
            : (CAN_EDIT ? 'yangi' : (HAFTA.length ? 'w'+HAFTA[HAFTA.length-1].id : 'yangi')));
  // ?hafta=<id> — ruxsat bilan tahrirlangan hafta saqlangach shu haftada qolamiz
  (function(){
    var m = /[?&]hafta=(\d+)/.exec(location.search);
    if (!m) return;
    for (var i = 0; i < HAFTA.length; i++) if (String(HAFTA[i].id) === m[1]) { sel = 'w' + m[1]; break; }
    try { history.replaceState(null, '', location.pathname + location.search.replace(/([?&])hafta=\d+&?/, '$1').replace(/[?&]$/, '') + location.hash); } catch (e) {}
  })();
  // ESKI HAFTA <-> YANGI ISH (2026-12-11, foydalanuvchi: «ҳамма жараёндаги иш «+ Янги ҳафта» бўлсин, эски ҳафтани
  // очганда тўлиқ тасдиқланган бўлиб турсин»): TASDIQLANGAN hafta — «амалдаги» ko'rinish (chapda tasdiqlangan
  // zanjir); «+ Янги ҳафта» va jarayondagi har qanday hafta (qoralama, zanjirda) — taklif (yangi ish) ko'rinishi
  function yangiIshmi(h){ return !h || h.status !== 'approved'; }
  function korinishga(h){
    var url = null;
    if (TAKLIF && !yangiIshmi(h)) url = '?limit=' + C.LIM_RAQAM + '&korinish=amaldagi&hafta=' + h.id;
    else if (C.AMALDAGI_REJIM && yangiIshmi(h)) url = '?limit=' + C.LIM_RAQAM + '&korinish=taklif' + (h ? '&hafta=' + h.id : '');
    if (!url) return false;
    location.href = url; return true;
  }
  (function(){
    var h0 = haftaTop(sel), eski = HAFTA.filter(function(x){ return !yangiIshmi(x); }), birga = HAFTA.filter(yangiIshmi);
    if (C.AMALDAGI_REJIM && yangiIshmi(h0) && eski.length) sel = 'w' + eski[eski.length - 1].id;
    else if (TAKLIF && h0 && !yangiIshmi(h0)) sel = birga.length ? 'w' + birga[birga.length - 1].id : 'yangi';
  })();
  var bolaklar = {};    // key -> [{qty, price, izoh}]
  var extralar = [];    // limitda yo'q ishlar: {name, bolim, unit, kind, qty, price, izoh}

  var FMT = (window.Intl && Intl.NumberFormat) ? new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 3}) : null;   // bir marta (har chaqiruvda yangi formatlovchi sekin edi, 2026-12-09)
  function fmt(n){ n = Math.round(n*1000)/1000; return FMT ? FMT.format(n) : n.toLocaleString('ru-RU', {maximumFractionDigits: 3}); }   // 3 kasr: 253,185 — yashirin 0,005 lar ko'rinsin (2026-10-21)
  function pf(v){ var x = parseFloat(String(v).replace(/\s/g,'').replace(',','.')); return isNaN(x)?0:x; }
  function esc(s){ var d=document.createElement('div'); d.textContent=s==null?'':String(s); return d.innerHTML.replace(/"/g,'&quot;').replace(/'/g,'&#39;'); }
  // Ҳафталик изоҳ: ✎ тугмаси билан очилади, ёзиб бўлгач (фокус кетганда) ўзи ёпилади;
  // изоҳ бор бўлса тугма сариқ ва матни кўрсатилади
  function wiBelgi(btn, ta){
    if (!btn || !ta) return;
    var bor = !!(ta.value||'').trim();
    btn.classList.toggle('has', bor);
    btn.title = bor ? ('Изоҳ: '+ta.value.trim()+' (очиш/ёпиш)') : (btn.classList.contains('iz-tgl') ? 'Изоҳ ёзиш' : 'Ҳафталикка изоҳ ёзиш');
  }
  function wiUla(btn, ta){
    if (!btn || !ta) return;
    ta.style.display = 'none';
    wiBelgi(btn, ta);
    btn.onclick = function(){
      var ochiq = ta.style.display === 'none';
      ta.style.display = ochiq ? '' : 'none';
      if (ochiq){ ta.focus(); izohKengay(ta); }
    };
    ta.addEventListener('blur', function(){ ta.style.display = 'none'; wiBelgi(btn, ta); });
    ta.addEventListener('input', function(){ wiBelgi(btn, ta); });
  }
  // (2026-10-23) Kengaytirish BATCH: so'rovlar navbatga yig'ilib keyingi kadrda bir o'tishda bajariladi —
  // har chaqiruvda alohida reflow (80 qatorda ~1 s) o'rniga ~10 ms. O'lchash: avval hammasi 'auto', keyin o'qish, keyin yozish.
  var kengayNavbat = [], kengayKadr = null, kengayTimer = null, kengayTimer2 = null;
  function izohKengay(el){
    if (!el || el.tagName!=='TEXTAREA') return;
    if (kengayNavbat.indexOf(el) < 0) kengayNavbat.push(el);
    if (!kengayKadr){
      // chizilgandan keyin (rAF -> setTimeout): o'lchash birinchi ko'rinishni ushlab turmasin (2026-12-09)
      kengayKadr = requestAnimationFrame(function(){ kengayTimer2 = setTimeout(kengayIshla, 0); });
      kengayTimer = setTimeout(kengayIshla, 150);   // yashirin oynada rAF kelmaydi — zaxira
    }
  }
  function kengayIshla(){
    if (kengayKadr) cancelAnimationFrame(kengayKadr);
    clearTimeout(kengayTimer); clearTimeout(kengayTimer2); kengayKadr = null; kengayTimer = null;
    var ts = kengayNavbat.filter(function(t){ return t.isConnected && t.offsetParent !== null; }); kengayNavbat = [];
    var eski = ts.map(function(t){ return t.style.height; });
    ts.forEach(function(t){ t.style.height = 'auto'; });
    var hs = ts.map(function(t){ return t.scrollHeight; });
    ts.forEach(function(t, i){ t.style.height = hs[i] ? (hs[i] + 2) + 'px' : eski[i]; });
  }
  // Saqlash/yuklashdan keyin, qator ko'rinish rejimi yoki qidiruv o'zgarganda — barcha nom/izoh kataklari qayta o'lchanadi
  // (yashirin paytda o'lchangan katak 1 qatorli bo'lib qoladi)
  // (2026-10-23) BATCH: avval hammasini 'auto' qilib, keyin o'lchab, keyin yozamiz — 246 ta katak uchun
  // 1 000 ms o'rniga ~10 ms (har katakda alohida o'lchash butun jadvalni qayta joylashtirardi)
  // Bir kadrda bir necha marta chaqirilsa (ochilishda: rAF, 300 ms, load, shriftlar, «Фақат сўралганлар») —
  // bitta o'tishga yig'iladi: har biri katta jadvalni to'liq qayta o'lchardi (2026-12-09)
  // CHIZILGANDAN KEYIN bajariladi (rAF -> setTimeout): avval jadval ekranga chiqadi, keyin kataklar o'lchanadi —
  // aks holda o'lchash birinchi ko'rinishni ushlab turardi (katta obyektda bo'sh jadval sekundlab turardi)
  function keyinroq(nom, fn){
    var h = keyinroq[nom] || (keyinroq[nom] = {});
    if (h.on) return;
    h.on = true;
    function ish(){ if (!h.on) return; h.on = false; clearTimeout(h.t); fn(); }
    requestAnimationFrame(function(){ setTimeout(ish, 0); });
    h.t = setTimeout(ish, 250);   // yashirin oynada rAF kelmaydi — zaxira
  }
  function nomKengayHammasi(){ keyinroq('nom', nomKengayHammasi0); }
  function nomKengayHammasi0(){
    document.querySelectorAll('#ljBody textarea, #yangiBody textarea, #boshqaBody textarea').forEach(function(t){ if (kengayNavbat.indexOf(t) < 0) kengayNavbat.push(t); });
    kengayIshla();
    sarlKengayHammasi();
  }
  // Блок/блокча САРЛАВҲАСИ ва масъул катаги ёзилган номга қараб ЁНГА кенгаяди (2026-11-27):
  // бошланғич кенглик — энг кичик, матн узун бўлса катак ўсади (сатр ичида, max — катак кенглиги)
  var SARL_SEL = 'input.lim-bn, input.lim-bm, input.yb-bolim, input.yb-masul', sarlCtx = null;
  function sarlKengay(inp){
    if (!inp) return;
    var min = parseInt(inp.dataset.minw || '', 10);
    if (!min){ min = parseInt(inp.style.width, 10) || 200; inp.dataset.minw = min; }
    try {
      if (!sarlCtx) sarlCtx = document.createElement('canvas').getContext('2d');
      var cs = getComputedStyle(inp);
      sarlCtx.font = cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily;
      var w = Math.ceil(sarlCtx.measureText(inp.value || inp.placeholder || '').width) + 34;
      inp.style.width = Math.max(min, w) + 'px';
      inp.style.maxWidth = '100%';
    } catch(e){}
  }
  function sarlKengayHammasi(){ keyinroq('sarl', sarlKengayHammasi0); }
  function sarlKengayHammasi0(){
    var els = Array.prototype.slice.call(document.querySelectorAll(SARL_SEL));
    try {
      if (!sarlCtx) sarlCtx = document.createElement('canvas').getContext('2d');
      var fontlar = els.map(function(inp){                 // O'QISH (bir marta joylashtirish)
        if (!inp.dataset.minw) inp.dataset.minw = parseInt(inp.style.width, 10) || 200;
        var cs = getComputedStyle(inp); return cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily;
      });
      els.forEach(function(inp, i){                         // YOZISH
        sarlCtx.font = fontlar[i];
        var w = Math.ceil(sarlCtx.measureText(inp.value || inp.placeholder || '').width) + 34;
        inp.style.width = Math.max(+inp.dataset.minw, w) + 'px'; inp.style.maxWidth = '100%';
      });
    } catch(e){}
  }
  document.addEventListener('input', function(e){
    var t = e.target; if (t && t.matches && t.matches(SARL_SEL)) sarlKengay(t);
  });
  window.addEventListener('load', nomKengayHammasi);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(nomKengayHammasi);
  // Katta summa yozilsa raqam katagi YONGA kengayadi (qiymat ko'rinib turadi)
  function raqamKengay(el){
    if (!el || el.type !== 'number') return;
    if (el.dataset.w0 === undefined){
      el.dataset.w0 = el.style.width || '';
      el.dataset.w0px = el.offsetWidth || 88;
    }
    var n = String(el.value || '').length;
    var kerak = (n + 3) * 8;   // ~1 raqam ≈ 8px (zaxira bilan)
    if (kerak > (+el.dataset.w0px)) el.style.width = Math.min(kerak, 170) + 'px';
    else el.style.width = el.dataset.w0;
  }
  function hammaRaqamKengay(){ keyinroq('raqam', hammaRaqamKengay0); }
  function hammaRaqamKengay0(){
    var t = document.getElementById('ljTbl'); if (!t) return;
    var els = Array.prototype.slice.call(t.querySelectorAll('input[type=number].wkin'));
    // Avval HAMMA boshlang'ich kengliklar o'qiladi, keyin yoziladi — o'qish/yozish almashinsa har katakda
    // butun jadval qayta joylashardi (2026-12-09)
    els.forEach(function(el){ if (el.dataset.w0 === undefined){ el.dataset.w0 = el.style.width || ''; el.dataset.w0px = el.offsetWidth || 88; } });
    els.forEach(raqamKengay);
  }
  // Kalit: nom + bo'lim + TUR (serverdagi _lj_key bilan bir xil)
  function wkKey(n, b, k){ return (n||'').trim().toLowerCase()+'|'+(b||'').trim().toLowerCase()+'|'+(k||'').trim().toLowerCase(); }
  // Tanlangan haftaning shu nom+bo'lim+tur bo'yicha qiymatlari (limitda yo'q qatorlar ham)
  function wkItems(h, name, bolim, kind){
    if (!h) return null;
    var k = wkKey(name, bolim, kind);
    var arr = h.items[k] || (h.boshqa||[]).filter(function(b){ return wkKey(b.name, b.bolim, b.kind) === k; });
    if (!arr || !arr.length) return null;
    var q = 0; arr.forEach(function(a){ q += (a.qty||0); });
    return { qty:q, price:arr[0].price||0, izoh:arr[0].izoh||'' };
  }
  function sanaQisqa(v, yil){
    if (!v) return '';
    var b = String(v).split('-');
    if (b.length !== 3) return v;
    return b[2] + '.' + b[1] + (yil ? '.' + b[0] : '');
  }
  function wkHeadYangila(){
    var th = document.getElementById('wkHead'); if (!th) return;
    var h = haftaTop(sel), edit = tahrirmi();
    var raqam = h ? h.raqam : (HAFTA.length + 1);
    var wsI = document.getElementById('wkStart'), weI = document.getElementById('wkEnd');
    var ws = (edit && wsI && wsI.value) ? wsI.value : (h ? h.ws : ''), we = (edit && weI && weI.value) ? weI.value : (h ? h.we : '');
    var davr = (ws && we) ? (sanaQisqa(ws) + ' – ' + sanaQisqa(we, true)) : (ws ? sanaQisqa(ws, true) : 'сана киритилмаган');
    th.textContent = raqam + '-ҳафта · ' + davr + ' ' + (edit ? '✏️' : '🔒');
    var pill = document.getElementById('wkPill');
    if (pill && (!h || edit)) pill.textContent = raqam + '-ҳафта · ' + davr;
  }
  function haftaTop(id){ for(var i=0;i<HAFTA.length;i++) if('w'+HAFTA[i].id===id) return HAFTA[i]; return null; }
  function tahrirmi(){ var h=haftaTop(sel); return CAN_EDIT && (sel==='yangi' ? !WK_FAQAT_EGASI : !!(h && !h.locked)); }
  function ishRows(){ return Array.prototype.slice.call(document.querySelectorAll('#ljBody tr.ish')); }

  // -------- ТАБЛАР --------
  // Ekranda faqat OXIRGI 6 hafta tabi (foydalanuvchi qarori, 2026-10-21); eskilari
  // «Ҳафталик тарих»da. Tanlangan (havola bilan ochilgan) eski hafta tabi baribir ko'rsatiladi.
  var TAB_SONI = 6, eskiOchiq = false;
  function renderTabs(){
    var t = document.getElementById('ljTabs'); t.innerHTML='';
    var yashirin = [];
    var korsat = HAFTA.filter(function(h, i){
      var ohirgi = i >= HAFTA.length - TAB_SONI;
      if (ohirgi || eskiOchiq || 'w'+h.id === sel) return true;
      yashirin.push(h); return false;
    });
    if (yashirin.length){
      var e = document.createElement('a');
      e.href = TARIX_URL || '#'; e.className = 'eski';
      e.textContent = '… эски ' + yashirin.length + ' ҳафта';
      e.title = 'Эски ҳафталар «Ҳафталик тарих»да. Шу ерда очиш учун босинг (ўнг тугма — тарихга ўтиш)';
      e.style.cssText = 'font-size:12px; color:#1f2937; text-decoration:none; padding:0 8px; align-self:center; white-space:nowrap;';
      e.onclick = function(ev){ ev.preventDefault(); eskiOchiq = true; renderTabs(); };
      t.appendChild(e);
    } else if (eskiOchiq && HAFTA.length > TAB_SONI){
      var y = document.createElement('a');
      y.href = '#'; y.textContent = '‹ фақат охирги ' + TAB_SONI + ' та';
      y.style.cssText = 'font-size:12px; color:#1f2937; text-decoration:none; padding:0 8px; align-self:center; white-space:nowrap;';
      y.onclick = function(ev){ ev.preventDefault(); eskiOchiq = false; renderTabs(); };
      t.appendChild(y);
    }
    korsat.forEach(function(h){
      var b = document.createElement('button');
      var belgi = h.ruxsat ? '🔓 таҳрир' : h.status==='draft' ? '✏️' : h.status==='dir' ? '⏳ дир.' :
                  h.status==='submitted' ? '⏳ адм.' : '🔒';
      b.textContent = h.raqam+'-ҳафта ('+h.sana+') ' + belgi;
      b.title = STATUS_NOMI[h.status] || h.status;
      b.className = (h.locked?'closed ':'') + ('w'+h.id===sel?'active':'');
      b.onclick = function(){ if (korinishga(h)) return; sel='w'+h.id; renderAll(); chizExtralar(); autoTikla(); if (window.ljToliqQoll) ljToliqQoll(); };
      t.appendChild(b);
    });
    // Tahrir huquqi yo'qlarga ham (direktor, proverchik): jarayondagi hafta yo'q bo'lsa — yangi ishni ko'rish tabi
    if ((CAN_EDIT && !WK_FAQAT_EGASI && DRAFT_ID===null) || ((TAKLIF || C.AMALDAGI_REJIM) && !HAFTA.some(yangiIshmi))){
      var b = document.createElement('button');
      b.textContent = '+ Янги ҳафта';
      b.className = 'yangi ' + (sel==='yangi'?'active':'');
      b.onclick = function(){ if (korinishga(null)) return; sel='yangi'; renderAll(); chizExtralar(); autoTikla(); if (window.ljToliqQoll) ljToliqQoll(); };
      t.appendChild(b);
    }
  }

  // -------- ЖАДВАЛ (таб алмашганда тоза қурилади) --------
  var korilganKey = {};   // renderAll ичида: ном+бўлим калити биринчи марта кўрилдими
  function renderAll(){
    renderTabs();
    korilganKey = {};
    var h = haftaTop(sel);
    var edit = tahrirmi();
    var raqam = h ? h.raqam : (HAFTA.length+1);
    if (edit && h){
      var ws0 = document.getElementById('wkStart'), we0 = document.getElementById('wkEnd');
      if (ws0) ws0.value = h.ws;
      if (we0) we0.value = h.we;
    }
    wkHeadYangila();
    // ---- ҲАФТАЛИК КАРТА: ҳолат плитаси, 6 босқичли занжир, амаллар (ҳафта табига қараб) ----
    (function(){
      var pill = document.getElementById('wkPill'), tile = document.getElementById('wkTile'),
          stepsEl = document.getElementById('wkSteps'), amal = document.getElementById('wkAmal'),
          prev = document.getElementById('wkPrev'), note = document.getElementById('wkNote');
      if (!pill || !tile || !stepsEl) return;
      var TARTIB = ['draft','snab','pto2','dir','prov','submitted'];
      var NOM = {draft:'ПТО', snab:'Снабжения', pto2:'ПТО хулосаси', dir:'Директор', prov:'Проверчик', submitted:'Админ'};
      var KUT = {snab:'Снабжения нархлашида', pto2:'ПТО хулосасида', dir:'Директор тасдиғида', prov:'Проверчик текширувида', submitted:'Админ тасдиғида'};
      function step(i, nom, holat, meta){
        return '<div class="lh-step '+holat+'"><span class="n">'+(holat==='ok' ? '✓' : (holat==='otkaz' ? '—' : i))+'</span><span class="nm">'+esc(nom)+'</span>'+
               (meta ? '<span class="mt" title="'+esc(meta)+'">'+esc(meta)+'</span>' : '')+'</div>';
      }
      function zanjir(status, meta){
        // status: draft → 1-қадам жорий; approved → ҳаммаси ✓
        var ji = status === 'approved' ? 99 : TARTIB.indexOf(status);
        if (ji < 0) ji = 0;
        return TARTIB.map(function(st, i){
          var holat = i < ji ? 'ok' : (i === ji ? 'joriy' : 'keyin');
          // Ходими йўқ босқич ўтказиб юборилган — «✓» эмас, «ўтказилди» (2026-11-27)
          if (holat === 'ok' && ((st === 'snab' && !meta.snab) || (st === 'pto2' && !meta.pto2 && !meta.snab) || (st === 'prov' && !meta.prov)))
            return step(i + 1, NOM[st], 'otkaz', 'ўтказилди');
          return step(i + 1, NOM[st], holat, holat === 'joriy' ? (status === 'draft' ? (meta.draft || 'ҳозир') : 'кутилмоқда') : (meta[st] || ''));
        }).join('');
      }
      function tileHtml(cls, tl, b, mt){
        tile.className = 'lh-tile ' + cls;
        tile.innerHTML = '<span class="tl">'+esc(tl)+'</span><b>'+b+'</b>'+(mt ? '<span class="mt">'+mt+'</span>' : '');
      }
      function orqagaForma(id, targetlar){
        var opts = targetlar.map(function(t){ return '<option value="'+t+'">'+(t === 'draft' ? 'ПТО (қоралама)' : NOM[t])+'га</option>'; }).join('');
        return '<form method="post" action="'+WK_ACT_TMPL.replace('123456789', id)+'" class="wk-sabab-f" style="margin:0; display:inline-flex; gap:5px; align-items:center;">'+
          '<input type="hidden" name="csrfmiddlewaretoken" value="'+CSRF_T+'"><input type="hidden" name="next" value="jadval"><input type="hidden" name="action" value="orqaga">'+
          '<select name="target" style="height:34px; padding:0 6px; border:1px solid #D5D9E0; border-radius:6px; font-size:12px;">'+opts+'</select>'+
          '<input type="text" name="reject_note" placeholder="сабаб (ихтиёрий)..." style="width:140px;">'+
          '<button type="submit" style="border:none; border-radius:8px; background:#B45309; color:#fff; padding:0 14px; height:34px; font-weight:700; font-size:12.5px; cursor:pointer;">↩ Орқага қайтариш</button></form>';
      }
      var tasdiq = HAFTA.filter(function(x){ return x.status === 'approved'; }).length;
      var boshqa = HAFTA.length - tasdiq;
      prev.textContent = HAFTA.length
        ? (tasdiq + ' та тасдиқланган, қулфланган' + (boshqa ? ' · ' + boshqa + ' та жараёнда' : ''))
        : 'ҳали ҳафта йўқ';
      var ruxsatTugma = (h && h.status !== 'draft' && ADMIN_RAW && !h.egasi)
        ? wkForma(h.id, 'tahrir_ruxsat', h.ruxsat ? '🔒 Рухсатни ёпиш' : '🔓 Таҳрирга рухсат бериш', h.ruxsat ? '#b45309' : '#1E5BB8', false) : '';
      var ruxsatMt = (h && h.egasi) ? ' · ✏️ сизнинг босқичингиз — ўзгартириб «Сақлаш», кейин тасдиқланг'
                   : (h && h.ruxsat) ? ' · 🔓 админ таҳрирга рухсат берган (бир марталик) — ўзгартириб «Сақлаш»ни босинг' : '';
      var acts = '';
      if (!h){
        pill.textContent = raqam + '-ҳафта · янги';
        tileHtml('warn', 'Ҳафта ҳолати', 'Янги ҳафта, сақланмаган', 'Ўзгаришлар фақат шу браузерда — «Сақлаш» қоралама қилади');
        stepsEl.innerHTML = zanjir('draft', {draft:'сиз'});
      } else {
        pill.textContent = h.raqam + '-ҳафта · ' + h.sana;
        var meta = {draft: h.kiritdi||'', snab: h.snab_by||'', pto2: h.pto2_by||'', dir: h.dir_by||'', prov: h.prov_by||'', submitted: h.adm_by||''};
        var kir = (h.kiritdi||'') + (h.kiritdi_at ? ' · ' + h.kiritdi_at : '');
        var qayt = (h.qaytarish ? '<br><span style="color:#B91C1C;">'+esc(h.qaytarish)+'</span>' : '');
        if (h.status === 'draft'){
          tileHtml('warn', 'Ҳафта ҳолати', 'Қоралама — ҳали юборилмаган', esc(kir) + esc(ruxsatMt) + qayt);
          stepsEl.innerHTML = zanjir('draft', meta);
        } else if (h.status === 'approved'){
          tileHtml('ok2', 'Ҳафта ҳолати', '✓ Тасдиқланган', esc((h.adm_by||'admin') + (h.adm_at ? ' · ' + h.adm_at : '')) + esc(ruxsatMt));
          stepsEl.innerHTML = zanjir('approved', meta);
          if (ADMIN_RAW){
            acts += ruxsatTugma +
              '<a href="'+QAYTAR_TMPL.replace('123456789', h.id)+'" class="lh-btn xs" style="color:#92400E; border-color:#F3D9A4;" '+
              'title="Сўров ПТО қораламасига қайтади — таҳрирлаб қайта юборади. Телеграм код сўралади.">↩ ПТОга қайтариш</a>';
          }
        } else {
          tileHtml('blue', 'Ҳафта ҳолати', KUT[h.status] || h.status, 'ПТО юборди: ' + esc(kir) + esc(ruxsatMt) + qayt);
          stepsEl.innerHTML = zanjir(h.status, meta);
          // Жорий босқич эгаси — олдинга / орқага
          var ji = TARTIB.indexOf(h.status), orq = TARTIB.slice(0, ji);
          if (h.paket){
            // PAKET (2026-12-10): ҳафталик умумий лимит билан БИРГА юради — тугмалар битта, чапдаги картада
            acts += '<div class="lh-row" id="wkPaketNote" style="color:#1e40af; font-weight:700;"><span class="t">📦 Умумий лимит билан БИРГА — '+
                    'олдинга юбориш, қайтариш ва тасдиқлаш чапдаги «Умумий лимит» картасида (иккаласи бирга ўтади).</span></div>';
          }
          else if (h.status === 'snab' && (WK_SNAB_ACTOR || ADMIN_RAW)) acts += wkForma(h.id, 'snab_return', '✓ Нархланди — ПТО хулосасига', '#15803D', false);
          else if (h.status === 'pto2' && CAN_EDIT && !WK_FAQAT_EGASI) acts += wkForma(h.id, 'pto_send_dir', '▶ Директорга юбориш', '#15803D', false);
          else if (h.status === 'dir' && WK_DIR_ACTOR) acts += wkForma(h.id, 'dir_approve', '✓ Тасдиқлаш (директор)', '#15803D', false);
          else if (h.status === 'prov' && (WK_PROV_ACTOR || ADMIN_RAW)) acts += wkForma(h.id, 'prov_approve', '✓ Текширилди — админга', '#15803D', false);
          else if (h.status === 'submitted' && ADMIN_RAW) acts += wkForma(h.id, 'approve', '✓ Тасдиқлаш (админ)', '#15803D', false);
          var egasi = !h.paket && ((h.status === 'snab' && WK_SNAB_ACTOR) || (h.status === 'pto2' && CAN_EDIT && !WK_FAQAT_EGASI) || (h.status === 'dir' && WK_DIR_ACTOR) ||
                      (h.status === 'prov' && WK_PROV_ACTOR) || ADMIN_RAW);
          if (egasi){
            var targ = ADMIN_RAW ? TARTIB.filter(function(t){ return t !== h.status && t !== 'submitted'; }) : orq;
            if (h.status === 'pto2' && !ADMIN_RAW) targ = ['draft', 'snab'];
            if (h.status === 'prov' && !ADMIN_RAW) targ = ['draft', 'dir'];
            if (targ.length) acts += orqagaForma(h.id, targ);
          }
          acts += ruxsatTugma;
        }
      }
      // Haftalik zanjiri doim ko'rinadi (2026-12-11, «занжир қисми икки томонда тураверсин»); birga bo'lsa qo'shimcha «Занжир битта»
      var birga = !!(C.ZANJIR_LIMITDA && (!h || h.status === 'draft' || h.paket));
      var bz = document.getElementById('wkBittaZanjir');
      if (bz) bz.style.display = birga ? '' : 'none';
      if (stepsEl.parentNode) stepsEl.parentNode.style.display = 'flex';
      amal.innerHTML = acts;
      if (note){
        var ns = note.querySelector('span');
        if (ns) ns.textContent = (h && h.ruxsat) ? 'Рухсат бир марталик: сақлангач ҳафта яна қулфланади (ҳолати ўзгармайди).'
                                : (h && h.status !== 'draft') ? 'Ҳафта қулф — қайта таҳрир учун админ рухсати керак.'
                                : 'Ҳафта юборилгач унинг устунлари қулфланади ва занжирга (снабжения → ПТО хулосаси → директор → проверчик → админ) ўтади.';
      }
    })();
    document.querySelectorAll('#ljBody tr.split').forEach(function(x){ x.remove(); });

    if (LIM_EDIT){
      // Blok sarlavhasi: bo'lim nomi va mas'ul ham tahrirlanadi
      document.querySelectorAll('#ljBody tr.block:not(.exhdr)').forEach(function(bt){
        var b = limBlok(bt.dataset.bolim);
        var subMi = blokchami(b.bolim);
        bt.cells[1].innerHTML = '<span style="display:inline-flex; gap:8px; align-items:center; flex-wrap:wrap;">'+
          (subMi ? ('<span class="bch-belgi">↳</span><span class="bch-ota" title="Асосий блок">'+esc(blokOta(b.bolim))+' ›</span>'+
                    '<input class="wkin tx lim-bn" value="'+esc(blokBola(b.bolim))+'" placeholder="блокча номи" style="width:220px; font-weight:700;">')
                 : '<input class="wkin tx lim-bn" value="'+esc(b.bolim)+'" placeholder="бўлим номи" style="width:280px; font-weight:700;">')+
          (subMi ? '' : '<input class="wkin tx lim-bm" value="'+esc(b.masul)+'" placeholder="масъул (ихтиёрий)" style="width:190px;">')+'</span>';
        bt.querySelector('.lim-bn').addEventListener('input', function(){
          if (subMi){ b.bolim = blokOta(b.bolim) + BLOKCHA + this.value; autoSaqla(); return; }
          // Asosiy blok qayta nomlansa — uning saqlangan blokchalari ham ergashadi
          var eski = blokOta(b.bolim), yangiNom = this.value;
          b.bolim = yangiNom;
          document.querySelectorAll('#ljBody tr.block.blokcha').forEach(function(ch){
            var cb = limBlok(ch.dataset.bolim);
            if (blokOta(cb.bolim) !== eski) return;
            cb.bolim = blokOta(yangiNom) + BLOKCHA + blokBola(cb.bolim);
            var lb = ch.querySelector('.bch-ota'); if (lb) lb.textContent = blokOta(yangiNom) + ' ›';
          });
          autoSaqla();
        });
        var lbm = bt.querySelector('.lim-bm');
        if (lbm) lbm.addEventListener('input', function(){ b.masul = this.value; autoSaqla(); });
        if (LIM_QATOR) bt.querySelectorAll('.lim-bn,.lim-bm').forEach(function(i){ i.disabled = true; i.title = '🔒 Қулф — фақат рухсат берилган қаторлар таҳрирланади'; });
      });
    }
    ishRows().forEach(function(tr){
      var key = tr.dataset.key;
      var vol = pf(tr.dataset.vol), price = pf(tr.dataset.price);
      var fq = pf(tr.dataset.fqty), fs = pf(tr.dataset.fsum);
      if (LIM_EDIT){
        // Умумий қатори ТЎЛИҚ таҳрирланади — янги блок қаторлари билан бир хил кўриниш
        var x = limRow(tr);
        vol = x.vol; price = x.price;
        tr.style.display = x.del ? 'none' : '';
        tr.cells[1].innerHTML = '<textarea class="wkin tx lim-n" rows="1" placeholder="иш номи..." title="'+(tr.dataset.sana ? 'Киритилган: '+esc(tr.dataset.sana) : '')+'">'+esc(x.name)+'</textarea>'+KSEL;
        izohKengay(tr.cells[1].querySelector('.lim-n'));
        var ksel = tr.querySelector('.lim-k'); ksel.value = x.kind || 'material';
        turChipUla(tr, ksel, x);
        tr.cells[3].innerHTML = '<input class="wkin kichik lim-u" value="'+esc(x.unit)+'" placeholder="бирл.">';
        tr.querySelector('.c-vol').innerHTML = '<input class="wkin lim-q" type="number" min="0" step="0.001" value="'+(vol||'')+'">';
        tr.querySelector('.c-price').innerHTML = '<input class="wkin lim-p" type="number" min="0" value="'+(price||'')+'">';
        // Бажарилган: лимитгача олинган қисм ҚЎЛДА (ҳафталиклар устига автоматик қўшилади)
        var wq0 = pf(tr.dataset.wq), ws0 = pf(tr.dataset.ws);
        // Katakda ЖАМИ бажарилган: ёзилган ҳафталиклар (автоматик) + қўлда киритилган қисм.
        // Фойдаланувчи ёзган сон жами ҳисобланади — ҳафталиклар ундан айирилиб, қолгани қўлда қисм бўлади
        var hint = ' title="Жами бажарилган = ҳафталиклар ('+fmt(wq0)+' / '+fmt(ws0)+', автоматик) + қўлда киритилган қисм"';
        tr.querySelector('.c-fqty').innerHTML = '<input class="wkin lim-bq" type="number" min="0" step="0.001" value="'+(((x.bq||0)+wq0)||'')+'" placeholder="0"'+hint+'>';
        tr.querySelector('.c-fsum').innerHTML = '<input class="wkin lim-bs" type="number" min="0" value="'+(((x.bs||0)+ws0)||'')+'" placeholder="0"'+hint+'>';
        fq = wq0 + (x.bq||0); fs = ws0 + (x.bs||0);
        tr.classList.remove('qr-on'); tr.classList.remove('qr-qulf');
        if (LIM_QATOR){
          if (qatorRuxsat(tr)) tr.classList.add('qr-on');
          else { tr.classList.add('qr-qulf'); tr.querySelectorAll('.lim-n,.lim-u,.lim-k,.lim-q,.lim-p,.lim-bq,.lim-bs').forEach(function(i){ i.disabled = true; i.title = '🔒 Қулф — бу қаторга админ рухсат бермаган'; }); }
        }
      } else {
        tr.querySelector('.c-vol').textContent = fmt(vol);
        tr.querySelector('.c-price').textContent = fmt(price);
        bajCell(tr, fq, fs);
      }
      tr.querySelector('.c-total').textContent = fmt(vol*price);
      tr.querySelector('.c-lqty').textContent = fmt(vol-fq);
      tr.querySelector('.c-lsum').textContent = fmt(vol*price-fs);

      var items = (h && h.items[key]) ? h.items[key] : [];
      var wq = tr.querySelector('.c-wq'), wp = tr.querySelector('.c-wp'),
          ws = tr.querySelector('.c-ws'), am = tr.querySelector('.c-amal'),
          iz = tr.querySelector('.c-izoh');
      // Бир хил ном + бўлим ИККИНЧИ марта: ҳафталик фақат биринчи қаторга тегишли
      var dubl = !!korilganKey[key]; korilganKey[key] = true;
      if (dubl){
        tr.dataset.dubl = '1';
        wq.innerHTML = '<span class="mute" style="font-size:11px; color:#B45309; white-space:normal;" title="Бу блокда шу номли қатор юқорида бор — ҳафталик ўша қаторга ёзилади. Бошқа иш бўлса, номини фарқланг (масалан изоҳини номга қўшинг).">↑ бир хил ном</span>';
        wp.textContent = ''; ws.textContent = ''; am.textContent = '';
        if (LIM_EDIT){ iz.innerHTML = '<textarea class="wkin tx lim-i" rows="1" placeholder="изоҳ...">'+esc(limRow(tr).izoh)+'</textarea>'; izohKengay(iz.querySelector('.lim-i')); }
        else iz.textContent = tr.dataset.izoh || '';
      } else {
        delete tr.dataset.dubl;
      }
      if (dubl){
        // (ҳафталик катаги йўқ — пастдаги шохлар ўтказиб юборилади)
      } else if (edit){
        var m = items.length ? items[0] : null;
        var q0 = m ? m.qty : 0, p0 = m ? m.price : price;
        // Ҳафталик изоҳ — ✎ тугмаси орқасида (ёзиб бўлгач ўзи ёпилади); Изоҳ устуни — ЛИМИТ изоҳи
        wq.innerHTML = '<span style="display:flex; gap:3px; align-items:flex-start;">'+
          '<input class="wkin in-q" type="number" min="0" step="0.001" value="'+(q0||'')+'" placeholder="0" style="flex:1; min-width:56px;">'+
          '<button type="button" class="wi-tgl in-i-tgl">✎</button>'+
          '<textarea class="wkin tx in-i" rows="1" placeholder="ҳафталик изоҳ..." style="display:none; flex:1; min-width:110px;">'+esc(m?m.izoh:'')+'</textarea></span>';
        wiUla(wq.querySelector('.in-i-tgl'), wq.querySelector('.in-i'));
        if (LIM_EDIT){
          iz.innerHTML = '<textarea class="wkin tx lim-i" rows="1" placeholder="изоҳ...">'+esc(limRow(tr).izoh)+'</textarea>';
          izohKengay(iz.querySelector('.lim-i'));
        } else {
          iz.textContent = tr.dataset.izoh || '';
        }
        wp.innerHTML = '<input class="wkin in-p" type="number" min="0" value="'+(p0||'')+'">';
        ws.textContent = fmt(q0*p0);
        am.innerHTML = '<button type="button" class="split-btn" title="Нарх ўзгарди — қаторни бўлиш">х</button>';
        am.querySelector('.split-btn').onclick = function(){ ochModal(key); };
        bolaklar[key] = items.slice(1).map(function(x){ return { qty:x.qty, price:x.price, izoh:x.izoh }; });
        chizBolaklar(tr, key, true);
      } else if (LIM_EDIT){
        // Ҳафта ёпиқ, лекин Умумий таҳрирланади (снаб/директор ёки ёпиқ ҳафта табида)
        wq.textContent = items.length ? fmt(items[0].qty) : '';
        wp.textContent = items.length ? fmt(items[0].price) : '';
        ws.textContent = items.length ? fmt(items[0].sum) : '';
        am.textContent = '';
        iz.innerHTML = '<textarea class="wkin tx lim-i" rows="1" placeholder="изоҳ...">'+esc(limRow(tr).izoh)+'</textarea>';
        izohKengay(iz.querySelector('.lim-i'));
        bolaklar[key] = items.length>1 ? items.slice(1).map(function(x){ return { qty:x.qty, price:x.price, izoh:x.izoh }; }) : [];
        if (items.length>1) chizBolaklar(tr, key, false);
      } else {
        wq.textContent = items.length ? fmt(items[0].qty) : '';
        wp.textContent = items.length ? fmt(items[0].price) : '';
        ws.textContent = items.length ? fmt(items[0].sum) : '';
        am.textContent = '';
        // Umumiy izoh doim ko'rinadi; haftalik izoh farqli bo'lsa — ostida alohida (2026-11-30)
        iz.textContent = tr.dataset.izoh || '';
        var hz0 = items.length && items[0].izoh ? items[0].izoh : '';
        if (hz0 && hz0 !== (tr.dataset.izoh||'')){
          var hzd = document.createElement('div'); hzd.className = 'iz-hafta'; hzd.textContent = 'Ҳафталик: ' + hz0; iz.appendChild(hzd);
        }
        if (items.length>1){
          bolaklar[key] = items.slice(1).map(function(x){ return { qty:x.qty, price:x.price, izoh:x.izoh }; });
          chizBolaklar(tr, key, false);
        } else bolaklar[key] = [];
      }
      if (LIM_QATOR && !qatorRuxsat(tr)){ var li0 = tr.querySelector('.lim-i'); if (li0) li0.disabled = true; }
      if (QR_ADMIN && tr.dataset.id){
        // Админ: шу қаторга алоҳида таҳрир рухсати (🔒 → 🔓)
        var qb = document.createElement('button'); qb.type = 'button'; qb.className = 'qr-btn' + (qatorRuxsat(tr) ? ' on' : '');
        qb.textContent = qatorRuxsat(tr) ? '🔓' : '🔒';
        qb.title = qatorRuxsat(tr) ? 'Рухсат берилган — бекор қилиш' : 'Шу қаторни таҳрирлашга рухсат бериш';
        qb.onclick = function(){ qrToggle(tr.dataset.id); };
        am.appendChild(qb);
      }
      if (LIM_EDIT && !(LIM_QATOR && !qatorRuxsat(tr))){
        // ✕ — мавжуд қаторни ўчириш (сақлашда занжирга/тўғридан кетади)
        var db = document.createElement('button'); db.type = 'button'; db.className = 'del-btn lim-del'; db.title = 'Қаторни ўчириш'; db.textContent = '✕';
        if (PROV_BOSQICH) db.title = 'Ҳафталикдан олиб ташлаш (Умумий лимитда қолади)';
        db.onclick = function(){
          var x0 = limRow(tr);
          if (PROV_BOSQICH){
            // Proverchik: ish turi faqat HAFTALIKdan olinadi — Умумий limit qatori o'chmaydi
            if (!confirm('«'+x0.name+'» ҳафталикдан олиб ташлансинми? Умумий лимитда қолади.')) return;
            var iq0 = tr.querySelector('.in-q'); if (iq0) iq0.value = '';
            bolaklar[key] = [];
            document.querySelectorAll('#ljBody tr.split[data-key="'+CSS.escape(key)+'"]').forEach(function(t){ t.remove(); });
            if (iq0) iq0.dispatchEvent(new Event('input', {bubbles:true}));
            hisobla();
            return;
          }
          if (fq > 0 && !confirm('«'+x0.name+'» бўйича бажарилган иш бор ('+fmt(fq)+'). Қатор барибир ўчирилсинми?')) return;
          if (fq <= 0 && !confirm('«'+x0.name+'» қатори лимитдан ўчирилсинми?')) return;
          x0.del = true; tr.style.display = 'none';
          document.querySelectorAll('#ljBody tr.split[data-key="'+CSS.escape(key)+'"]').forEach(function(t){ t.style.display = 'none'; });
          hisobla();
        };
        am.appendChild(db);
      }
    });
    // limitda yo'q qatorlar
    extralar = (h && h.boshqa) ? h.boshqa.map(function(x){
      return { name:x.name, bolim:x.bolim, unit:x.unit, kind:x.kind||'material',
               qty:x.qty, price:x.price, izoh:x.izoh||'' };
    }) : [];
    // avanslar (blok / qator) — joriy haftadan
    avanslar = {};
    ((h && h.avans) ? h.avans : []).forEach(function(a){
      (avanslar[a.bolim||''] = avanslar[a.bolim||''] || []).push({ qator: a.qator||null, sum: a.sum||0, izoh: a.izoh||'' });
    });
    chizExtralar();
    chizAvanslar();
    chizYangiBloklar();
    hisobla();
  }

  function rowDel(tr){ var x = LIM_EDIT && tr.dataset.id ? limRows[tr.dataset.id] : null; return !!(x && x.del); }
  function rowDelKey(key){ if (!LIM_EDIT || !key) return false; var tr = document.querySelector('#ljBody tr.ish[data-key="'+CSS.escape(key)+'"]'); return !!(tr && rowDel(tr)); }
  function rowVol(tr){ var i=tr.querySelector('.lim-q'); return i?pf(i.value):pf(tr.dataset.vol); }
  function rowPrice(tr){ var i=tr.querySelector('.lim-p'); return i?pf(i.value):pf(tr.dataset.price); }

  // Jadval qayta chizilganda sahifa/jadval aylantirilgan joyida qoladi (2026-12-05, «юқорига сурилиб кетаяпти»)
  function joyiniSaqla(fn){
    var w = document.querySelector('.lj-wrap'), y = window.scrollY, wt = w ? w.scrollTop : 0, wl = w ? w.scrollLeft : 0;
    // Hali aylantirilmagan (sahifa endi ochildi) — saqlanadigan joy yo'q: chizilgach o'lchash (katta jadvalda
    // ~0,4 s majburiy qayta joylashtirish) shart emas (2026-12-09, «секин очиляпти»)
    if (!y && !wt && !wl){ fn(); return; }
    fn();
    if (w){ w.scrollTop = wt; w.scrollLeft = wl; }
    if (window.scrollY !== y) window.scrollTo(window.scrollX, y);
  }
  // -------- + Блок (бўлим) — админ янги лимит блоки қўшади --------
  function chizYangiBloklar(){ joyiniSaqla(chizYangiBloklar0); }
  function chizYangiBloklar0(){
    var tb = document.getElementById('yangiBody'); tb.innerHTML='';
    ybSubs = [];
    document.querySelectorAll('#ljBody tr.extra.yb-ich, #ljBody tr.yb-keyin').forEach(function(t){ t.remove(); });
    yangiBloklar = yangiBloklar.filter(function(b){ return b.ichida === undefined || b.rows.length; });
    if (!yangiBloklar.some(function(b){ return b.ichida === undefined && b.keyin === undefined; })){
      // Blok yo'q bo'lsa ham jadval ICHIDA qo'shish tugmasi turadi
      if (BLOK_EDIT && !TAKLIF_NARX){
        var addr0 = document.createElement('tr'); addr0.className = 'yb-addrow';
        addr0.innerHTML = '<td style="padding:0;"></td><td colspan="16" style="background:#f6f9fd; padding:1px 8px;">'+
          '<button type="button" class="blk-add yb-addblok0" style="margin-left:0; padding:0 8px; font-size:11px; line-height:17px;">+ Янги блок (бўлим)</button></td>';
        addr0.querySelector('.yb-addblok0').onclick = yangiBlokQosh;
        tb.appendChild(addr0);
      }
      if (!yangiBloklar.length) return;
    }
    yangiBloklar.forEach(function(blk, bi){
      // Mavjud blok ICHIGA qo'shilgan qatorlar — sarlavhasiz, o'sha blokning «+ Қатор» qatori oldiga
      var ichAnchor = null;
      if (blk.ichida !== undefined){
        ichAnchor = document.querySelector('#ljBody tr.lim-addrow[data-bolim="'+CSS.escape(blk.ichida)+'"]');
        if (!ichAnchor || !(LIM_EDIT || LIM_QOSH)) return;
      }
      // Mavjud blokdan KEYIN qo'shilgan yangi blok — o'sha blok yakunidan so'ng chiziladi
      var keyinAnchor = null;
      if (blk.keyin !== undefined && (LIM_EDIT || LIM_QOSH)){
        var la = document.querySelector('#ljBody tr.lim-addrow[data-bolim="'+CSS.escape(blk.keyin)+'"]');
        keyinAnchor = la ? la.nextElementSibling : null;   // «Блок якуни» qatori
        while (keyinAnchor && keyinAnchor.nextElementSibling && keyinAnchor.nextElementSibling.classList.contains('yb-keyin'))
          keyinAnchor = keyinAnchor.nextElementSibling;
      }
      function ins(el){
        if (keyinAnchor){ el.classList.add('yb-keyin'); keyinAnchor.after(el); keyinAnchor = el; }
        else tb.appendChild(el);
      }
      var hr = document.createElement('tr'); hr.className='block'; hr.dataset.bi = bi;
      var subMi = blokchami(blk.bolim);
      if (subMi) hr.classList.add('blokcha');
      hr.innerHTML = '<td></td><td colspan="14"><span style="display:inline-flex; gap:8px; align-items:center; flex-wrap:wrap;">'+
        (subMi ? ('<span class="bch-belgi">↳</span><span class="bch-ota" title="Асосий блок">'+esc(blokOta(blk.bolim))+' ›</span>'+
                  '<input class="wkin tx yb-bolim yb-bola" value="'+esc(blokBola(blk.bolim))+'" placeholder="блокча номи (масалан: майда)" style="width:220px; font-weight:700;">') : '')+
        (subMi ? '' : '<input class="wkin tx yb-bolim" value="'+esc(blk.bolim||'')+'" placeholder="'+(TAKLIF_EDIT?'бўлим номи (бўш — «Бўлимсиз қаторлар»)':'бўлим номи (масалан: 1-этаж иш ҳақлари)')+'" style="width:280px; font-weight:700;">')+
        (subMi ? '' : '<input class="wkin tx yb-masul" value="'+esc(blk.masul||'')+'" placeholder="масъул (ихтиёрий)" style="width:190px;">')+   // блокчага масъул шарт эмас (2026-11-18)
        (TAKLIF_EDIT ? '' : '<span style="font-weight:400; font-size:11px; color:#8a5a00;">(янги блок — «Лимитни юбориш» билан занжирга кетади)</span>')+'</span></td>'+
        '<td class="ctr"><button type="button" class="del-btn" title="Блокни ўчириш">✕</button></td>';
      if ((TAKLIF_QULF && blk.rows.some(function(x){ return x.asl; })) || TAKLIF_NARX){
        hr.querySelectorAll('.yb-bolim,.yb-masul').forEach(function(i){ i.disabled = true; if (TAKLIF_NARX) i.title = 'Бу босқичда фақат НАРХ таҳрирланади'; });
        var hdb = hr.querySelector('.del-btn'); if (hdb) hdb.remove();
      }
      hr.querySelector('.yb-bolim').addEventListener('input', function(){
        if (subMi){ blk.bolim = blokOta(blk.bolim) + BLOKCHA + this.value; }
        else {
          // Asosiy (yangi) blok qayta nomlansa — uning blokchalari ham ergashadi
          var eski = blokOta(blk.bolim), yangiNom = this.value;
          blk.bolim = yangiNom;
          if (eski) yangiBloklar.forEach(function(b, j){
            if (b === blk || b.ichida !== undefined || b.keyin !== blk.keyin || !blokchami(b.bolim) || blokOta(b.bolim) !== eski) return;
            b.bolim = blokOta(yangiNom) + BLOKCHA + blokBola(b.bolim);
            var lb = document.querySelector('tr.block[data-bi="'+j+'"] .bch-ota'); if (lb) lb.textContent = blokOta(yangiNom) + ' ›';
          });
        }
        taklifDirty = true; hisoblaKechik(350);
      });
      hr.querySelector('.yb-bolim').addEventListener('change', function(){ yangiNomlarNoyob(); });
      var ybm = hr.querySelector('.yb-masul');
      if (ybm) ybm.addEventListener('input', function(){ blk.masul = this.value; taklifDirty = true; autoSaqla(); });
      var hdbtn = hr.querySelector('.del-btn');   // qulf (TAKLIF_QULF) blokda tugma yo'q — avval shu yerda JS yiqilib jadval bo'sh qolardi (2026-10-23)
      if (hdbtn) hdbtn.onclick = function(){
        var bor = blk.rows.some(function(x){ return (x.name||'').trim() || x.vol>0; });
        if (bor && !confirm('"'+blk.bolim+'" блокида маълумот бор. Барибир ўчирилсинми?')) return;
        yangiBloklar.splice(bi,1); taklifDirty = true; chizYangiBloklar(); hisobla();
      };
      if (!ichAnchor) ins(hr);
      var blokTrs = [], rqBosh = 0;   // shu blok qatorlarining tr'lari (raqamlash uchun)
      function raqamla(){
        blokTrs.forEach(function(t, i){ t.cells[0].textContent = rqBosh + i + 1; });
      }
      function qatorYasa(x){
        var r = document.createElement('tr'); r.className='extra'; r._ybx = x; r.dataset.bi = bi;
        if (ichAnchor || keyinAnchor) r.className += ' yb-ich';
        var wEdit = tahrirmi();   // hafta ustuni faqat PTO/admin tahriridagi ochiq haftada
        if (TAKLIF_EDIT && x._wkTab !== sel){
          // Taklif/qoralama qatori: tanlangan haftaning saqlangan qiymatlari
          var its0 = wkItems(haftaTop(sel), x.name, blkBolim(blk), x.kind || 'material');
          x.wq = its0 ? its0.qty : 0; x.wp = its0 ? its0.price : 0; x.wi = its0 ? its0.izoh : '';
          x._wkTab = sel;
        }
        var liveQ = wEdit ? (x.wq||0) : 0, liveS = wEdit ? (x.wq||0)*((x.wp||0)||(x.price||0)) : 0;
        r.innerHTML = '<td class="ctr"></td>'+
          '<td><textarea class="wkin tx yb-n" rows="1" placeholder="иш номи..."'+(x.sana ? ' title="Киритилган: '+esc(x.sana)+'"' : '')+'>'+esc(x.name||'')+'</textarea>'+
          (x.sana ? '<span style="font-size:10px; color:#1f2937; white-space:nowrap; margin-left:4px;">'+esc(x.sana)+'</span>' : '')+
          '<span class="q-belgi"></span>'+(x.tarix ? '<span class="q-tarix" title="'+esc(x.tarix)+'">📜</span>' : '')+
          oizHtml(x)+
          '<select class="ksel yb-k"><option value="material">Материал</option><option value="labor">Иш ҳақи</option><option value="machinery">Машина части</option><option value="other">Кўзда тутилмаган</option></select></td>'+
          '<td><textarea class="wkin tx yb-i" rows="1" placeholder="изоҳ...">'+esc(x.izoh||'')+'</textarea></td>'+
          '<td class="ctr"><input class="wkin kichik yb-u" value="'+esc(x.unit||'')+'" placeholder="бирл."></td>'+
          '<td class="num"><input class="wkin yb-q" type="number" min="0" step="0.001" value="'+(x.vol||'')+'"></td>'+
          '<td class="num"><input class="wkin yb-p" type="number" min="0" value="'+(x.price||'')+'"></td>'+
          '<td class="num yb-s">'+fmt((x.vol||0)*(x.price||0))+'</td>'+
          '<td class="num"><input class="wkin yb-bq" type="number" min="0" step="0.001" value="'+(((x.bq||0)+(x.fq||0))||'')+'" placeholder="0" title="Жами бажарилган = ҳафталиклар ('+fmt(x.fq||0)+', автоматик) + қўлда киритилган қисм"></td>'+
          '<td class="num"><input class="wkin yb-bs" type="number" min="0" value="'+(((x.bs||0)+(x.fs||0))||'')+'" placeholder="0" title="Жами бажарилган сумма = ҳафталиклар ('+fmt(x.fs||0)+') + қўлда"></td>'+
          '<td class="num yb-lq">'+fmt((x.vol||0)-(x.fq||0)-(x.bq||0)-liveQ)+'</td><td class="num yb-ls">'+fmt((x.vol||0)*(x.price||0)-(x.fs||0)-(x.bs||0)-liveS)+'</td>'+
          (wEdit
            ? ('<td class="ctr yb-wu">'+esc(x.unit||'')+'</td>'+
               '<td class="num"><span style="display:flex; gap:3px; align-items:flex-start;">'+
               '<input class="wkin yb-wq" type="number" min="0" step="0.001" value="'+(x.wq||'')+'" placeholder="0" style="flex:1; min-width:56px;">'+
               '<button type="button" class="wi-tgl yb-wi-tgl">✎</button>'+
               '<textarea class="wkin tx yb-wi" rows="1" placeholder="ҳафталик изоҳ..." style="display:none; flex:1; min-width:110px;">'+esc(x.wi||'')+'</textarea></span></td>'+
               '<td class="num"><input class="wkin yb-wp" type="number" min="0" value="'+(x.wp||'')+'"></td>'+
               '<td class="num yb-ws">'+fmt((x.wq||0)*(x.wp||0))+'</td>')
            : ((x.wq||0) ? ('<td class="ctr">'+esc(x.unit||'')+'</td><td class="num">'+fmt(x.wq)+'</td><td class="num">'+fmt(x.wp||0)+'</td><td class="num">'+fmt((x.wq||0)*(x.wp||0))+'</td>')
                           : '<td class="ctr dim">—</td><td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td>'))+
          '<td class="ctr"><button type="button" class="del-btn" title="Қаторни ўчириш">✕</button></td>';
        r.querySelector('.yb-k').value = x.kind||'material';
        turChipUla(r, r.querySelector('.yb-k'), x);
        if (C.TAKLIF_ZANJIR && TAKLIF_EDIT){
          // O'zgarish izohi (2026-12-14): qator o'zgarsa ko'rinadi; yozilmasa — tarixda foydalanuvchi ismi
          var oz = document.createElement('textarea'); oz.className = 'wkin tx yb-oiz'; oz.rows = 1; oz.value = x.oizoh || '';
          oz.placeholder = '✎ ўзгариш изоҳи (нега?) — ёзилмаса исмингиз ёзилади';
          oz.addEventListener('input', function(){ x.oizoh = this.value; taklifDirty = true; autoSaqla(); });
          r.cells[1].insertBefore(oz, r.cells[1].querySelector('.yb-k'));
        }
        if (QR_ADMIN && x.asl){
          // Админ: шу (тасдиқланган) қаторни занжирдаги таклифда таҳрирга очиш (🔒 → 🔓), 2026-12-05
          var qrOn = QATOR_RUXSAT.indexOf(String(x.asl)) >= 0, qb2 = document.createElement('button');
          qb2.type = 'button'; qb2.className = 'qr-btn' + (qrOn ? ' on' : ''); qb2.textContent = qrOn ? '🔓' : '🔒';
          qb2.title = qrOn ? 'Рухсат берилган — бекор қилиш' : 'Шу қаторни босқич эгасига таҳрирга очиш';
          qb2.onclick = function(){ qrToggle(x.asl); };
          r.lastElementChild.insertBefore(qb2, r.lastElementChild.firstChild);
        }
        if (TAKLIF_QULF && x.asl && QATOR_RUXSAT.indexOf(String(x.asl)) < 0){
          // Тасдиқланган қатор — қулф: фақат ўқилади (ҳафталик устуни очиқ)
          r.querySelectorAll('.yb-n,.yb-u,.yb-q,.yb-p,.yb-i,.yb-bq,.yb-bs,.yb-k').forEach(function(i){ i.disabled = true; i.title = '🔒 Тасдиқланган қатор — ўзгартириш учун админ рухсати керак'; });
          var db0 = r.querySelector('.del-btn'); if (db0) db0.remove();
        } else if (TAKLIF_NARX){
          // Таъминотчи / директор / проверчик — ФАҚАТ НАРХ (2026-10-24)
          r.querySelectorAll((TAKLIF_NOM ? '' : '.yb-n,') + (TAKLIF_HAJM ? '' : '.yb-q,') + '.yb-u,.yb-i,.yb-bq,.yb-bs,.yb-k').forEach(function(i){ i.disabled = true; i.title = TAKLIF_HAJM ? 'Бу босқичда нарх ва ҳажм таҳрирланади (ном — ПТО ва админ)' : 'Бу босқичда фақат НАРХ таҳрирланади (ном/миқдор — ПТО ва админ)'; });
          if (TAKLIF_HAJM){ var ybq = r.querySelector('.yb-q'); if (ybq){ ybq.style.background = '#fef9c3'; ybq.title = 'Проверчик: ҳажмни ўзгартириш мумкин'; } }
          var ybp = r.querySelector('.yb-p'); if (ybp){ ybp.style.background = '#fef9c3'; ybp.title = 'Нархни киритинг'; }
          if (TAKLIF_NOM){ var ybn = r.querySelector('.yb-n'); if (ybn){ ybn.style.background = '#fef9c3'; ybn.title = 'Снабжения: номни тўғрилаш мумкин'; } }
          var db1 = r.querySelector('.del-btn'); if (db1) db1.remove();
        }
        var rdel = r.querySelector('.del-btn');
        if (rdel && PROV_BOSQICH && x.srv) rdel.title = 'Ҳафталикдан олиб ташлаш (Умумий лимитда қолади)';
        if (rdel) rdel.onclick = function(){
          if (PROV_BOSQICH && x.srv){
            // Proverchik: saqlangan qator faqat HAFTALIKdan olinadi — Умумий (taklif) qatori qoladi
            if (!confirm('«'+(x.name||'')+'» ҳафталикдан олиб ташлансинми? Умумий лимитда қолади.')) return;
            x.wq = 0; x.wi = '';
            taklifDirty = true;
            chizYangiBloklar(); hisobla();
            return;
          }
          if ((x.fq||0) > 0 && !confirm('«'+(x.name||'')+'» бўйича бажарилган иш бор ('+fmt(x.fq)+'). Қатор барибир ўчирилсинми?')) return;
          var i0 = blk.rows.indexOf(x);
          if (i0 > -1) blk.rows.splice(i0, 1);
          taklifDirty = true;
          chizYangiBloklar(); hisobla();
        };
        wiUla(r.querySelector('.yb-wi-tgl'), r.querySelector('.yb-wi'));
        [['yb-n','name'],['yb-u','unit'],['yb-k','kind'],['yb-q','vol'],['yb-p','price'],
         ['yb-i','izoh'],['yb-wq','wq'],['yb-wp','wp'],['yb-wi','wi'],['yb-bq','bq'],['yb-bs','bs']].forEach(function(pr){
          var inp = r.querySelector('.'+pr[0]);
          if (!inp) return;
          inp.addEventListener('input', function(){
            izohKengay(inp);
            var raqam = (pr[1]==='vol'||pr[1]==='price'||pr[1]==='wq'||pr[1]==='wp'||pr[1]==='bq'||pr[1]==='bs');
            x[pr[1]] = raqam ? pf(inp.value) : inp.value;
            taklifDirty = true;
            // Бажарилган катагида ЖАМИ ёзилади — ҳафталиклар айирилиб қўлда қисм сақланади
            if (pr[1]==='bq') x.bq = Math.max(0, x.bq - (x.fq||0));
            if (pr[1]==='bs'){ x.bs = Math.max(0, x.bs - (x.fs||0)); x.bsQolda = true; }
            if ((pr[1]==='bq' || pr[1]==='price') && !x.bsQolda){
              x.bs = Math.round((x.bq||0) * (x.price||0) * 100) / 100;
              var bsI = r.querySelector('.yb-bs'); if (bsI) bsI.value = (x.bs + (x.fs||0)) || '';
            }
            if (pr[1]==='price' && !(x.wp||0)){ var wpI=r.querySelector('.yb-wp'); if (wpI && !wpI.value) wpI.placeholder = inp.value; }
            r.querySelector('.yb-s').textContent = fmt((x.vol||0)*(x.price||0));
            var lq1 = wEdit ? (x.wq||0) : 0, ls1 = wEdit ? (x.wq||0)*((x.wp||0)||(x.price||0)) : 0;
            r.querySelector('.yb-lq').textContent = fmt((x.vol||0)-(x.fq||0)-(x.bq||0)-lq1);
            r.querySelector('.yb-ls').textContent = fmt((x.vol||0)*(x.price||0)-(x.fs||0)-(x.bs||0)-ls1);
            var wu=r.querySelector('.yb-wu'); if (wu) wu.textContent = x.unit||'';
            var ws2=r.querySelector('.yb-ws'); if (ws2) ws2.textContent = fmt((x.wq||0)*((x.wp||x.price)||0));
            // KETMA-KET kiritish: oxirgi qatorga nom yozilishi bilan YANGI qator
            // o'zi qo'shiladi — tanlangan TUR keyingi qatorga meros bo'ladi
            if (pr[1]==='name' && r._turKorinish) r._turKorinish();
            if (pr[1]==='name' && (x.name||'').trim() &&
                blk.rows[blk.rows.length-1] === x){
              var yx = { name:'', unit:'', kind:x.kind||'material', vol:0, price:0 };
              blk.rows.push(yx);
              var nr = qatorYasa(yx);
              r.after(nr);
              raqamla();
            }
            hisoblaKechik(matnMaydonmi(pr[1]) ? 350 : 120);
          });
          inp.addEventListener('change', function(){ hisobla(); });
        });
        blokTrs.push(r);
        izohKengay(r.querySelector('.yb-n'));
        izohKengay(r.querySelector('.yb-i'));
        izohKengay(r.querySelector('.yb-wi'));
        return r;
      }
      if (ichAnchor){
        // Raqamlash mavjud qatorlardan davom etadi
        var t0 = ichAnchor.previousElementSibling;
        while (t0 && !t0.classList.contains('block')){ if (t0.classList.contains('ish') && !rowDel(t0)) rqBosh++; t0 = t0.previousElementSibling; }
        blk.rows.forEach(function(x){ ichAnchor.parentNode.insertBefore(qatorYasa(x), ichAnchor); });
        raqamla();
        return;
      }
      blk.rows.forEach(function(x){ ins(qatorYasa(x)); });
      raqamla();
      // Блок якуни — mavjud bloklardagi kabi (hisobla() to'ldiradi)
      var sub = document.createElement('tr'); sub.className = 'subtotal';
      sub.innerHTML = '<td colspan="6" style="text-align:right;">Блок якуни:</td>'+
        '<td class="num s-total"></td><td></td><td class="num s-fsum"></td>'+
        '<td></td><td class="num s-lsum"></td><td colspan="3"></td>'+
        '<td class="num s-wsum"></td><td></td>';
      ins(sub);
      ybSubs[bi] = sub;
      // Blok YAKUNIDA qo'shish tugmalari: shu blokka qator / yana yangi blok
      var addr = document.createElement('tr'); addr.className = 'yb-addrow';
      addr.innerHTML = '<td style="padding:0;"></td><td colspan="16" style="background:#f6f9fd; padding:1px 8px;">'+
        (TAKLIF_NARX ? '' : '<button type="button" class="blk-add yb-addqator" style="margin-left:0; padding:0 8px; font-size:11px; line-height:17px;">+ Қатор</button>')+
        (TAKLIF_NARX ? '' : '<button type="button" class="blk-add yb-addblokcha" style="margin-left:6px; padding:0 8px; font-size:11px; line-height:17px;" title="Шу блок ичида блокча (масалан: майда / катта)">+ Блокча</button>')+
        (TAKLIF_NARX ? '' : '<button type="button" class="blk-add yb-addblok" style="margin-left:6px; padding:0 8px; font-size:11px; line-height:17px;">+ Янги блок</button>')+'</td>';
      var aq0 = addr.querySelector('.yb-addqator'); if (aq0) aq0.onclick = function(){
        var oxk = blk.rows.length ? (blk.rows[blk.rows.length-1].kind||'material') : 'material';
        blk.rows.push({name:'',unit:'',kind:oxk,vol:0,price:0});
        chizYangiBloklar(); hisobla();
        // shu blokning oxirgi qatoriga fokus
        var qs = document.querySelectorAll('tr.extra[data-bi="'+yangiBloklar.indexOf(blk)+'"] .yb-n');
        if (qs.length) qs[qs.length-1].focus();
      };
      var ab0 = addr.querySelector('.yb-addblok'); if (ab0) ab0.onclick = function(){
        if (blk.keyin !== undefined) keyinBlokQosh(blk.keyin); else yangiBlokQosh();
      };
      var abc = addr.querySelector('.yb-addblokcha'); if (abc) abc.onclick = function(){ blokchaQosh(blk, hr); };
      ins(addr);
    });
  }
  // Yangi (saqlanmagan) blok ichida blokcha: massivda o'sha blok va uning blokchalaridan KEYIN turadi,
  // shuning uchun jadvalda ham shu blok ichida chiziladi
  function blokchaQosh(blk, hr){
    var ota = blokOta(blkBolim(blk));
    if (!ota){ alert('Аввал блокка ном беринг — блокча шу ном ичида очилади.'); var bi0 = hr && hr.querySelector('.yb-bolim'); if (bi0) bi0.focus(); return; }
    var j = yangiBloklar.indexOf(blk);
    while (j + 1 < yangiBloklar.length){
      var nx = yangiBloklar[j + 1];
      if (nx.ichida !== undefined || nx.keyin !== blk.keyin || !blokchami(nx.bolim) || blokOta(nx.bolim) !== ota) break;
      j++;
    }
    var yb = { bolim: ota + BLOKCHA, masul:'', rows:[{name:'',unit:'',kind:'material',vol:0,price:0}] };
    if (blk.keyin !== undefined) yb.keyin = blk.keyin;
    yangiBloklar.splice(j + 1, 0, yb);
    taklifDirty = true;
    chizYangiBloklar(); hisobla();
    var inp = document.querySelector('tr.block[data-bi="'+(j + 1)+'"] .yb-bolim');
    if (inp) inp.focus();
  }
  function yangiBlokQosh(nomi){
    if (!BLOK_EDIT){ alert('⏳ Лимит сўрови занжирда ёки сизда ҳуқуқ йўқ — ҳозир блок қўшилмайди.'); return; }
    taklifDirty = true;
    yangiBloklar.push({ bolim:(typeof nomi === 'string' ? nomi : ''), masul:'',
      rows:[{name:'',unit:'',kind:'material',vol:0,price:0}] });
    chizYangiBloklar(); hisobla();
    var bls = document.querySelectorAll('#yangiBody .yb-bolim');
    if (bls.length){ var inp = bls[bls.length-1]; inp.focus(); var n = inp.value.length; try { inp.setSelectionRange(n, n); } catch(e){} }
  }
  // Mavjud blokdan KEYIN yangi blok (jadvalning o'sha joyida paydo bo'ladi)
  function keyinBlokQosh(bolim0, nomi){
    if (!(LIM_EDIT || LIM_QOSH)){ alert('⏳ Лимит сўрови занжирда ёки сизда ҳуқуқ йўқ — ҳозир блок қўшилмайди.'); return; }
    yangiBloklar.push({ bolim:nomi||'', masul:'', keyin: bolim0,
      rows:[{name:'',unit:'',kind:'material',vol:0,price:0}] });
    chizYangiBloklar(); hisobla();
    var inp = document.querySelector('#ljBody tr.block[data-bi="'+(yangiBloklar.length-1)+'"] .yb-bolim');
    if (inp){ inp.focus(); var n = inp.value.length; try { inp.setSelectionRange(n, n); } catch(e){} }
  }

  function chizBolaklar(tr, key, edit){
    var lst = bolaklar[key] || [];
    var anchor = tr;
    lst.forEach(function(b, i){
      var s = document.createElement('tr');
      s.className = 'split';
      s.dataset.key = key; s.dataset.bi = i;
      s.innerHTML = '<td class="ctr">↳</td>'+
        '<td>'+esc(tr.dataset.name)+' <span style="font-size:11px;">(янги нарх)</span></td>'+
        '<td style="font-size:11.5px; color:#5c2a73;">'+(edit?('<input class="wkin tx bz-i" value="'+esc(b.izoh||'')+'" placeholder="изоҳ">'):esc(b.izoh||''))+'</td>'+
        '<td class="ctr dim">—</td><td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td>'+
        '<td class="num dim">—</td><td class="num dim">—</td>'+
        '<td class="num dim">—</td><td class="num dim">—</td>'+
        '<td class="ctr">'+esc(tr.dataset.unit)+'</td>'+
        '<td class="num">'+(edit?('<input class="wkin bz-q" type="number" min="0" step="0.001" value="'+(b.qty||'')+'">'):fmt(b.qty))+'</td>'+
        '<td class="num">'+(edit?('<input class="wkin bz-p" type="number" min="0" value="'+(b.price||'')+'">'):fmt(b.price))+'</td>'+
        '<td class="num bz-s">'+fmt((b.qty||0)*(b.price||0))+'</td>'+
        '<td class="ctr">'+(edit?'<button type="button" class="del-btn" title="Бўлакни ўчириш">✕</button>':'')+'</td>';
      anchor.parentNode.insertBefore(s, anchor.nextSibling);
      anchor = s;
      if (edit){
        var sdel = s.querySelector('.del-btn'); if (sdel) sdel.onclick = function(){
          bolaklar[key].splice(+s.dataset.bi, 1); redrawKey(key);
        };
        ['bz-q','bz-p','bz-i'].forEach(function(cls){
          var inp = s.querySelector('.'+cls);
          if (inp) inp.addEventListener('input', function(){
            var bb = bolaklar[key][+s.dataset.bi];
            if (cls==='bz-q') bb.qty = pf(inp.value);
            if (cls==='bz-p') bb.price = pf(inp.value);
            if (cls==='bz-i') bb.izoh = inp.value;
            s.querySelector('.bz-s').textContent = fmt((bb.qty||0)*(bb.price||0));
            hisoblaKechik(cls==='bz-i' ? 350 : 120);
          });
        });
      }
    });
  }

  function redrawKey(key){
    document.querySelectorAll('#ljBody tr.split').forEach(function(x){
      if (x.dataset.key === key) x.remove();
    });
    var tr = document.querySelector('#ljBody tr.ish[data-key="'+CSS.escape(key)+'"]');
    if (tr) chizBolaklar(tr, key, tahrirmi());
    hisobla();
  }

  // Tur tanlangach select IXCHAM CHIPGA aylanadi; chip bosilsa qayta ochiladi
  var KIND_NOMLARI = { material:'Материал', labor:'Иш ҳақи', machinery:'Машина ч.', other:'Кўзда т.' };
  // «Аванс» qatori: umumiy limit jamiga KIRMAYDI, haftalik jamiga KIRADI (2026-10-23)
  function qatorTuri(tr){ var x = (LIM_EDIT && tr.dataset.id) ? limRows[tr.dataset.id] : null; return (x && x.kind) || tr.dataset.kind || 'material'; }
  function turChipUla(r, sel, x){
    if (!sel) return;
    var chip = document.createElement('span');
    chip.className = 'k-chip';
    chip.title = 'Турни ўзгартириш учун босинг';
    sel.after(chip);
    function korinish(){
      var yashir = (x.name||'').trim() && !r._turOchiq;
      sel.style.display = yashir ? 'none' : '';
      chip.style.display = yashir ? '' : 'none';
      chip.textContent = KIND_NOMLARI[x.kind||'material'] || (x.kind||'');
      chip.className = 'k-chip ' + (x.kind||'material');
    }
    chip.onclick = function(){ r._turOchiq = true; korinish(); sel.focus(); };
    sel.addEventListener('change', function(){ x.kind = sel.value; r._turOchiq = false; korinish(); });
    sel.addEventListener('blur', function(){ r._turOchiq = false; korinish(); });
    r._turKorinish = korinish;
    korinish();
  }

  // -------- 🔍 Излаш + Тури бўйича filtr (birga ishlaydi) --------
  var LJ_KF = 'all';   // tanlangan tur (Барчаси / material / labor / ...)
  function ljQidirla(){
    var qi = document.getElementById('ljQidir');
    var q = (qi && qi.value || '').trim().toLowerCase();
    function matn(t){
      var ichki = Array.prototype.map.call(t.querySelectorAll('input, textarea'),
                                           function(i){ return i.value || ''; }).join(' ');
      return ((t.textContent || '') + ' ' + ichki).toLowerCase();
    }
    ['ljBody', 'yangiBody', 'boshqaBody'].forEach(function(id){
      var tb = document.getElementById(id);
      if (!tb) return;
      var grp = [];
      function flush(){
        if (!grp.length) return;
        // Блок сарлавҳаси (бўлим номи, масъул) мос келса — бутун блок кўринади;
        // акс ҳолда ҚАТОРМА-ҚАТОР: фақат излашга мос келган қаторлар қолади
        var sarl = grp.filter(function(t){ return t.classList.contains('block') || t.classList.contains('exhdr'); });
        var blokOk = !q || sarl.some(function(t){ return matn(t).indexOf(q) > -1; });
        var lastKind = null, lastOk = false, bironBor = false, dataBor = false;
        var vis = grp.map(function(t){
          var chetki = t.classList.contains('block') || t.classList.contains('exhdr') ||
                       t.classList.contains('subtotal') || t.classList.contains('yb-addrow') ||
                       t.classList.contains('lim-addrow');
          if (chetki) return null;
          dataBor = true;
          var s = t.querySelector('.lim-k, .yb-k, .ex-k');
          var k = s ? s.value : (t.dataset.kind || null);
          if (!k) k = lastKind; else lastKind = k;
          var qOk;
          if (t.classList.contains('split')) qOk = lastOk || blokOk || matn(t).indexOf(q) > -1;   // бўлак — ўз қатори билан бирга
          else { qOk = blokOk || matn(t).indexOf(q) > -1; lastOk = qOk; }
          var ok = qOk && (LJ_KF === 'all' || !k || k === LJ_KF);
          if (ok) bironBor = true;
          return ok;
        });
        if (!dataBor) bironBor = blokOk;   // бўш блок — фақат сарлавҳасига қаралади
        grp.forEach(function(t, i){
          if ((t.classList.contains('ish') || t.classList.contains('split')) && rowDelKey(t.dataset.key)){ t.style.display = 'none'; return; }   // ўчирилган қатор
          t.style.display = (vis[i] === null ? bironBor : vis[i]) ? '' : 'none';
        });
        grp = [];
      }
      Array.prototype.forEach.call(tb.rows, function(tr){
        if (tr.classList.contains('pblock') || tr.classList.contains('psubtotal')){ flush(); return; }   // pastda alohida
        if (tr.classList.contains('block') || tr.classList.contains('exhdr')) flush();
        grp.push(tr);
      });
      flush();
    });
    otaGuruhlar().forEach(function(g){
      var kor = g.bloklar.some(function(b){ return b.style.display !== 'none'; });
      g.p.style.display = kor ? '' : 'none'; if (g.s) g.s.style.display = kor ? '' : 'none';
    });
    // Натижа сони — излаш майдони ёнида
    var cnt = document.getElementById('ljQidirN');
    if (cnt){
      if (!q) cnt.textContent = '';
      else {
        var n = 0;
        document.querySelectorAll('#ljBody tr.ish, #yangiBody tr.extra, #boshqaBody tr.extra').forEach(function(t){ if (t.style.display !== 'none') n++; });
        cnt.textContent = n ? (n + ' та натижа') : 'топилмади';
      }
    }
    nomKengayHammasi();
  }
  (function(){
    var qi = document.getElementById('ljQidir');
    if (qi) qi.addEventListener('input', ljQidirla);
    // Излаш майдони: тозалаш тугмаси
    var qWrap = document.getElementById('lhSearch'), qCl = document.getElementById('ljQidirCl');
    if (qi && qWrap){
      var qBor = function(){ qWrap.classList.toggle('bor', !!qi.value); };
      qi.addEventListener('input', qBor); qBor();
      if (qCl) qCl.onclick = function(){ qi.value = ''; qBor(); ljQidirla(); qi.focus(); };
    }
    // Тўлиқ олинган қаторлар — кўрсатиш/яшириш (ҳар объект учун эслаб қолинади)
    // Режимлар: 0 — ҳаммаси, 1 — тўлиқларни яшириш, 2 — ФАҚАТ тўлиқ олинганлар
    var tKor = document.getElementById('lhToliqKor'), tYash = document.getElementById('lhToliqYash'),
        tFaqat = document.getElementById('lhToliqFaqat'), tWrap = document.getElementById('jadvalWrap');
    // АВТОМАТИК (2026-12-10, фойдаланувчи: «тўлиқ бажарилган қисми кейинги ҳафтада кўринмасин, қолдиқ иш турлари
    // кўринсин»): ТАҲРИРЛАНАЁТГАН (янги/қоралама) ҳафтада — «Яшириш», ёпиқ (эски) ҳафтада — «Ҳаммаси». Фойдаланувчи
    // тугмани ўзи босса — шу ҳафта учун эслаб қолинади (калит ҳафта билан).
    if (tKor && tYash && tFaqat && tWrap){
      var tKey0 = 'ljtoliq2_' + C.PK + '_' + C.LIM_RAQAM + '_';
      function tKey(){ return tKey0 + sel; }
      function tQoy(rejim, saqla){
        rejim = (rejim === 1 || rejim === 2) ? rejim : 0;
        // «Фақат тўлиқ» va «Фақат сўралганлар» birga — so'ralgan qatorlar yashirinib, faqat bo'lim va jami qolardi
        // (2026-12-16). Oxirgi bosilgani yutadi; hafta almashganda eslab qolingan «Фақат тўлиқ» -> «Ҳаммаси».
        var sorOn = tWrap.classList.contains('sor-faqat');
        if (rejim === 2 && sorOn){ if (saqla && window.ljSorQoy) window.ljSorQoy(false); else rejim = 0; }
        tWrap.classList.toggle('toliq-yashir', rejim === 1);
        tWrap.classList.toggle('toliq-faqat', rejim === 2);
        tKor.classList.toggle('on', rejim === 0); tYash.classList.toggle('on', rejim === 1); tFaqat.classList.toggle('on', rejim === 2);
        // «Фақат тўлиқ» ESLAB QOLINMAYDI (2026-12-16): bir martalik ko'rish; keyingi ochilishda so'ralgan qatorlar yashirin qolmasin
        if (saqla){ try { if (rejim === 2) localStorage.removeItem(tKey()); else localStorage.setItem(tKey(), String(rejim)); } catch(e){} }
        nomKengayHammasi();
      }
      tKor.onclick = function(){ tQoy(0, true); };
      tYash.onclick = function(){ tQoy(1, true); };
      tFaqat.onclick = function(){ tQoy(2, true); };
      var tOgoh = document.getElementById('lhToliqOgohBtn'); if (tOgoh) tOgoh.onclick = function(){ tQoy(0, true); };
      window.ljToliqRejim = tQoy;
      window.ljToliqQoll = function(){
        var r = null; try { r = localStorage.getItem(tKey()); } catch(e){}
        var rr = r !== null ? (parseInt(r, 10) || 0) : -1;
        tQoy(rr === 0 || rr === 1 ? rr : (tahrirmi() ? 1 : 0), false);   // eski eslab qolingan «2» — e'tiborsiz
      };
      window.ljToliqQoll();
    }
    // «Фақат сўралганлар» — танланган ҳафтада сўралган қаторлар (ҳар объект/лимит учун эслаб қолинади)
    var sBtn = document.getElementById('btnSoralgan'), sWrap = document.getElementById('jadvalWrap');
    if (sBtn && sWrap){
      var sKey = 'ljsoralgan_' + C.PK + '_' + C.LIM_RAQAM;
      function sQoy(on){
        sWrap.classList.toggle('sor-faqat', on);
        sBtn.classList.toggle('on', on); sBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
        try { localStorage.setItem(sKey, on ? '1' : '0'); } catch(e){}
        nomKengayHammasi();
      }
      window.ljSorQoy = sQoy;
      sBtn.onclick = function(){
        var on = !sWrap.classList.contains('sor-faqat');
        if (on && sWrap.classList.contains('toliq-faqat') && window.ljToliqRejim) window.ljToliqRejim(0, true);
        sQoy(on);
      };
      var sR0 = false; try { sR0 = localStorage.getItem(sKey) === '1'; } catch(e){}
      if (sR0 && sWrap.classList.contains('toliq-faqat') && window.ljToliqRejim) window.ljToliqRejim(0, false);
      sQoy(sR0);
    }
    // Тасдиқланган лимитга қўшимча сўров (2026-12-03): фақат янги/ўзгарган қаторлар, қолгани яширин
    var fBtn = document.getElementById('btnFarq'), fWrap = document.getElementById('jadvalWrap');
    if (C.FARQ_REJIM && fBtn && fWrap){
      var fOch = document.getElementById('btnFarqOch');
      function fQoy(on){
        fWrap.classList.toggle('farq-faqat', on);
        fBtn.classList.toggle('on', on); fBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
        farqBelgila();
        nomKengayHammasi();
      }
      fBtn.onclick = function(){ fQoy(!fWrap.classList.contains('farq-faqat')); };
      if (fOch) fOch.onclick = function(){ fQoy(false); };
      fQoy(!!C.FARQ_BOSH);
    }
    // «Жараён қандай ишлайди» — очиш/ёпиш
    var hBtn = document.getElementById('lhHelpBtn'), hBox = document.getElementById('lhHelp');
    if (hBtn && hBox) hBtn.onclick = function(){
      var och = !hBox.classList.contains('show');
      hBox.classList.toggle('show', och); hBtn.setAttribute('aria-expanded', och ? 'true' : 'false');
    };
    var tbar = document.getElementById('ljTurbar');
    if (tbar) tbar.addEventListener('click', function(e){
      var b = e.target.closest('.tchipf');
      if (!b) return;
      LJ_KF = b.dataset.k || 'all';
      tbar.querySelectorAll('.tchipf').forEach(function(x){ x.classList.toggle('on', x === b); });
      ljQidirla();
    });
  })();

  // -------- АВАНС (масъулга): блокка ёки аниқ қаторга боғланади --------
  // Умумий жамига КИРМАЙДИ, ҳафталик жамига КИРАДИ. Назорат: бажарилган + сўралган + аванс ≤ лимит.
  var avanslar = {};   // bolim -> [{qator:id|null, sum, izoh}]  (жорий таҳрирланаётган ҳафта)
  function blokMasul(bolim){ var b = document.querySelector('#ljBody tr.block[data-bolim="'+CSS.escape(bolim)+'"]'); return b ? (b.dataset.masul||'') : ''; }
  function blokQatorlari(bolim){
    return ishRows().filter(function(tr){ return (tr.dataset.bolim||'') === bolim && !rowDel(tr) && tr.dataset.id; });
  }
  function avNom(bolim, qator){
    if (qator){ var tr = document.querySelector('#ljBody tr.ish[data-id="'+qator+'"]'); var nm = tr ? ((LIM_EDIT ? limRow(tr).name : tr.dataset.name)||'') : ''; return 'Аванс · ' + nm; }
    return 'Аванс · ' + (blokMasul(bolim) || bolim || 'блок');
  }
  function avOldin(bolim, qator){   // ёпиқ ҳафталардаги аванс (шу мақсадга)
    if (qator) return pf((AV_FAKT.qator||{})[String(qator)]);
    return pf((AV_FAKT.blok||{})[bolim]);
  }
  function avBlokOldin(bolim){     // блок + унинг қаторларига берилган ёпиқ аванслар
    var s0 = avOldin(bolim, null);
    blokQatorlari(bolim).forEach(function(tr){ s0 += avOldin(bolim, tr.dataset.id); });
    return s0;
  }
  function avJoriy(bolim){ return (avanslar[bolim]||[]).reduce(function(a,x){ return a + (x.sum||0); }, 0); }
  function avJoriyQator(id){ var t = 0; Object.keys(avanslar).forEach(function(b){ (avanslar[b]||[]).forEach(function(x){ if (String(x.qator||'') === String(id)) t += (x.sum||0); }); }); return t; }
  function chizAvanslar(){
    document.querySelectorAll('#ljBody tr.avans').forEach(function(x){ x.remove(); });
    var edit = tahrirmi();
    document.querySelectorAll('#ljBody tr.subtotal').forEach(function(st){
      var bolim = st.dataset.bolim || '';
      var btn = st.querySelector('.blk-avans'); if (btn){ btn.style.display = (edit && AVANS_KORSAT) ? '' : 'none'; btn.onclick = function(){ avansQosh(bolim); }; }
      var list = avanslar[bolim] || [];
      list.forEach(function(a, i){
        var r = document.createElement('tr'); r.className = 'avans'; r.dataset.bolim = bolim; r._av = a;
        var oldin = avOldin(bolim, a.qator);
        var nomHtml;
        if (edit){
          var opts = '<option value="">Блок жами'+(blokMasul(bolim) ? ' · '+esc(blokMasul(bolim)) : '')+'</option>';
          blokQatorlari(bolim).forEach(function(tr){ var nm = LIM_EDIT ? limRow(tr).name : tr.dataset.name; opts += '<option value="'+tr.dataset.id+'"'+(String(a.qator||'')===String(tr.dataset.id)?' selected':'')+'>'+esc(nm)+'</option>'; });
          nomHtml = '<span style="display:flex; gap:4px; align-items:center;"><b style="color:#0f766e; white-space:nowrap;">💵 Аванс →</b><select class="ksel av-t" style="max-width:260px;">'+opts+'</select></span>';
        } else {
          nomHtml = '<b style="color:#0f766e;">💵 '+esc(avNom(bolim, a.qator))+'</b><span class="mute" style="font-size:10.5px; margin-left:6px;">'+(a.qator ? 'қаторга' : 'блокка')+'</span>';
        }
        r.innerHTML = '<td class="ctr">💵</td><td>'+nomHtml+'</td>'+
          '<td>'+(edit ? '<textarea class="wkin tx av-i" rows="1" placeholder="изоҳ (кимга, нима учун)">'+esc(a.izoh||'')+'</textarea>' : '<span style="font-size:11.5px; color:#1f2937;">'+esc(a.izoh||'')+'</span>')+'</td>'+
          '<td class="ctr">сўм</td><td class="num dim">—</td><td class="num dim">—</td>'+
          '<td class="num av-old" title="Олдинги (ёпиқ) ҳафталарда берилган аванс">'+((edit && oldin) ? '<span class="mute" style="font-size:11px;">олдин '+fmt(oldin)+'</span>' : '')+'</td>'+
          '<td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td>'+
          '<td class="num av-qol" title="Аванс айирилгандан кейин қолган"></td>'+
          '<td class="ctr">сўм</td>'+
          '<td class="num">'+(edit ? '<input class="wkin av-s" type="number" min="0" value="'+(a.sum||'')+'" placeholder="сумма">' : fmt(a.sum))+'</td>'+
          '<td class="num dim">—</td><td class="num av-ws">'+fmt(a.sum||0)+'</td>'+
          '<td class="ctr">'+(edit ? '<button type="button" class="del-btn" title="Авансни ўчириш">✕</button>' : '')+'</td>';
        if (edit){
          r.querySelector('.av-t').addEventListener('change', function(){ a.qator = this.value ? +this.value : null; autoSaqla(); chizAvanslar(); hisobla(); });
          r.querySelector('.av-s').addEventListener('input', function(){ a.sum = pf(this.value); r.querySelector('.av-ws').textContent = fmt(a.sum); autoSaqla(); hisoblaKechik(120); });
          var ai = r.querySelector('.av-i'); ai.addEventListener('input', function(){ a.izoh = this.value; izohKengay(ai); autoSaqla(); });
          r.querySelector('.del-btn').onclick = function(){ list.splice(i, 1); autoSaqla(); chizAvanslar(); hisobla(); };
        }
        st.parentNode.insertBefore(r, st);
        if (edit) izohKengay(r.querySelector('.av-i'));
      });
    });
  }
  function avansQosh(bolim){
    if (!tahrirmi()){ alert('🔒 Ёпилган ҳафтага аванс қўшилмайди'); return; }
    (avanslar[bolim] = avanslar[bolim] || []).push({ qator:null, sum:0, izoh:'' });
    chizAvanslar(); hisobla();
    var rr = document.querySelectorAll('#ljBody tr.avans[data-bolim="'+CSS.escape(bolim)+'"]');
    var last = rr[rr.length-1]; if (last){ var i0 = last.querySelector('.av-s'); if (i0) i0.focus(); }
  }

  // -------- Лимитда йўқ ишлар (+ Иш) --------
  // Бўлими мавжуд блокка мос келса — қатор ШУ БЛОК ИЧИДА (якунидан олдин)
  // кўринади, акс ҳолда пастдаги «Лимитда йўқ ишлар» бўлимида туради.
  function chizExtralar(){
    document.querySelectorAll('#ljBody tr.extra:not(.yb-ich), #boshqaBody tr.extra, #ljTbl tr.exhdr').forEach(function(x){ x.remove(); });
    var tb = document.getElementById('boshqaBody');
    var edit = tahrirmi();
    if (!extralar.length){ hisobla(); return; }
    var boshqalar = [];
    extralar.forEach(function(x, i){
      var r = document.createElement('tr'); r.className='extra'; r.dataset.ei = i;
      if (edit){
        r.innerHTML = '<td class="ctr">+</td>'+
          '<td><input class="wkin tx ex-n" value="'+esc(x.name||'')+'" placeholder="иш номи...">'+
          '<input class="wkin tx ex-b" list="ljBolimList" value="'+esc(x.bolim||'')+'" placeholder="бўлим (ихтиёрий)" style="margin-top:2px;">'+
          '<select class="ksel ex-k"><option value="material">Материал</option><option value="labor">Иш ҳақи</option><option value="machinery">Машина части</option><option value="other">Кўзда тутилмаган</option></select></td>'+
          '<td><textarea class="wkin tx ex-i" rows="1" placeholder="изоҳ">'+esc(x.izoh||'')+'</textarea></td>'+
          '<td class="ctr dim">—</td><td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td>'+
          '<td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td>'+
          '<td class="ctr"><input class="wkin kichik ex-u" value="'+esc(x.unit||'')+'" placeholder="бирл."></td>'+
          '<td class="num"><input class="wkin ex-q" type="number" min="0" step="0.001" value="'+(x.qty||'')+'"></td>'+
          '<td class="num"><input class="wkin ex-p" type="number" min="0" value="'+(x.price||'')+'"></td>'+
          '<td class="num ex-s">'+fmt((x.qty||0)*(x.price||0))+'</td>'+
          '<td class="ctr"><button type="button" class="del-btn" title="Ўчириш">✕</button></td>';
        r.querySelector('.ex-k').value = x.kind || 'material';
        turChipUla(r, r.querySelector('.ex-k'), x);
        var rdel = r.querySelector('.del-btn'); if (rdel) rdel.onclick = function(){ extralar.splice(+r.dataset.ei,1); chizExtralar(); hisobla(); };
        [['ex-n','name'],['ex-b','bolim'],['ex-i','izoh'],['ex-u','unit'],['ex-q','qty'],['ex-p','price'],['ex-k','kind']].forEach(function(pr){
          var inp = r.querySelector('.'+pr[0]);
          inp.addEventListener('input', function(){
            izohKengay(inp);
            var xx = extralar[+r.dataset.ei];
            xx[pr[1]] = (pr[1]==='qty'||pr[1]==='price') ? pf(inp.value) : inp.value;
            if (pr[1]==='name' && r._turKorinish) r._turKorinish();
            r.querySelector('.ex-s').textContent = fmt((xx.qty||0)*(xx.price||0));
            hisoblaKechik(matnMaydonmi(pr[1]) ? 350 : 120);
          });
        });
      } else {
        r.innerHTML = '<td class="ctr">+</td>'+
          '<td>'+esc(x.name)+' <span class="kbadge" title="Тури">'+esc(KIND_NOMLARI[x.kind||'material']||(x.kind==='avans'?'Аванс':''))+'</span>'+(x.bolim?(' <span style="font-size:10.5px; color:#1f2937;">📁 '+esc(x.bolim)+'</span>'):'')+'</td>'+
          '<td style="font-size:11.5px; color:#1f2937;">'+esc(x.izoh||'')+'</td>'+
          '<td class="ctr dim">—</td><td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td>'+
          '<td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td><td class="num dim">—</td>'+
          '<td class="ctr">'+esc(x.unit)+'</td>'+
          '<td class="num">'+fmt(x.qty)+'</td><td class="num">'+fmt(x.price)+'</td><td class="num">'+fmt((x.qty||0)*(x.price||0))+'</td><td></td>';
      }
      // Mos blok ichiga (yakunidan oldin) joylashtirish
      var joy = null;
      var bnom = (x.bolim||'').trim();
      if (bnom){
        var blk = document.querySelector('#ljBody tr.block[data-bolim="'+CSS.escape(bnom)+'"]');
        if (blk){
          var t = blk.nextElementSibling;
          while (t && !t.classList.contains('subtotal') && !t.classList.contains('block')) t = t.nextElementSibling;
          if (t && t.classList.contains('subtotal')) joy = t;
        }
      }
      if (joy){ joy.parentNode.insertBefore(r, joy); izohKengay(r.querySelector('.ex-i')); }
      else boshqalar.push(r);
    });
    if (boshqalar.length){
      var hr = document.createElement('tr'); hr.className='exhdr block';
      hr.innerHTML = '<td></td><td colspan="14">Лимитда йўқ ишлар (тасдиқлангач умумий лимит рўйхатига қўшилади)</td><td></td>';
      tb.appendChild(hr);
      boshqalar.forEach(function(rr){ tb.appendChild(rr); izohKengay(rr.querySelector('.ex-i')); });
    }
  }
  function ishQosh(bolim){
    if (!tahrirmi()){ alert('🔒 Ёпилган ҳафтага иш қўшилмайди'); return; }
    extralar.push({ name:'', bolim:bolim||'', unit:'', kind:'material', qty:0, price:0, izoh:'' });
    chizExtralar();
    var oxirgi = document.querySelector('tr.extra[data-ei="'+(extralar.length-1)+'"] .ex-n');
    if (oxirgi) oxirgi.focus();
  }

  // -------- ҲИСОБ + ХАТО --------
  function rowWeek(tr){
    var key = tr.dataset.key, q=0, s=0;
    if (tr.dataset.dubl) return { q:0, s:0 };   // бир хил номли 2-қатор — ҳафталик биринчисида
    if (tahrirmi()){
      var iq = tr.querySelector('.in-q'), ip = tr.querySelector('.in-p');
      var mq = iq?pf(iq.value):0, mp = ip?pf(ip.value):0;
      q += mq; s += mq*mp;
      (bolaklar[key]||[]).forEach(function(b){ q+=(b.qty||0); s+=(b.qty||0)*(b.price||0); });
      var wsC = tr.querySelector('.c-ws'); if (wsC && iq) wsC.textContent = fmt(mq*mp);
    } else {
      var h = haftaTop(sel);
      ((h&&h.items[key])||[]).forEach(function(x){ q+=x.qty; s+=x.sum; });
    }
    return { q:q, s:s };
  }

  // YOZISH TEZLIGI (2026-10-23): hisobla() butun jadvalni qayta hisoblaydi — har tugma bosilganda
  // chaqirilsa uzun jadvalda yozish sekinlashadi. Matn maydonlarida yozish to'xtagach ishlaydi.
  var hisoblaT = null;
  function hisoblaKechik(ms){ clearTimeout(hisoblaT); hisoblaT = setTimeout(function(){ hisoblaT = null; hisobla(); }, ms || 120); }
  function matnMaydonmi(k){ return k === 'name' || k === 'izoh' || k === 'unit' || k === 'wi' || k === 'masul' || k === 'bolim'; }
  function setT(el, v){ if (el && el.textContent !== v) el.textContent = v; }
  // «Бажарилган» = фақат АДМИН ТАСДИҚЛАГАН ҳафталар (data-tq/ts); занжирдаги ҳафталар (ва жорий
  // қоралама) — остида «⏳ жараёнда», Қолганни камайтиради, лекин бажарилганга кирмайди (2026-12-05)
  function bajCell(tr, fqJ, fsJ){
    var tq = tr.dataset.tq != null ? pf(tr.dataset.tq) : fqJ, ts = tr.dataset.ts != null ? pf(tr.dataset.ts) : fsJ;
    var jq = fqJ - tq, js = fsJ - ts;
    [['.c-fqty', tq, jq], ['.c-fsum', ts, js]].forEach(function(a){
      var el = tr.querySelector(a[0]); if (!el) return;
      var h = esc(fmt(a[1])) + (Math.abs(a[2]) > 0.0005 ? '<div class="baj-jar" title="Тасдиқланмаган (занжирдаги ёки жорий) ҳафталиклар — Қолгандан айирилган, лекин бажарилган эмас">⏳ +' + esc(fmt(a[2])) + '</div>' : '');
      if (el.innerHTML !== h) el.innerHTML = h;
    });
    return fsJ - ts;
  }   // DOM o'zgarmasa yozmaydi (observer yuki kam)
  // ИЗОҲ УСТУНИ ✎ ТУГМАСИ ОРҚАСИДА (2026-11-30, фойдаланувчи): ҳафталик изоҳ каби — жадвал ихчам,
  // «Иш тури» кенг. Ёзиладиган майдон ✎ босилганда катак устида очилади; матн — ✎ босилганда кўринади.
  // Чоп ва Excelда изоҳлар ТЎЛИҚ матн бўлиб чиқади. Ҳамма қатор турлари (оддий, таклиф, лимитда йўқ,
  // аванс, бўлак) учун битта жой — 3-катак.
  function izohUstun(){
    ['ljBody', 'yangiBody', 'boshqaBody'].forEach(function(id){
      var tb = document.getElementById(id); if (!tb) return;
      Array.prototype.forEach.call(tb.rows, function(tr){
        if (tr.cells.length < 10) return;                 // блок сарлавҳаси / якун
        var td = tr.cells[2];
        if (!td || td.querySelector(':scope > .iz-tgl')) return;
        td.classList.add('iz-td');
        var btn = document.createElement('button');
        btn.type = 'button'; btn.className = 'wi-tgl iz-tgl'; btn.textContent = '✎';
        var f = td.querySelector('textarea.tx, input.tx');
        if (f){
          f.classList.add('iz-pop');
          td.insertBefore(btn, td.firstChild);
          if (f.disabled){ btn.disabled = true; }
          wiUla(btn, f);
          btn.title = (f.value||'').trim() ? ('Изоҳ: ' + f.value.trim()) : 'Изоҳ ёзиш';
          return;
        }
        var matn = (td.textContent || '').trim();
        if (!matn){ td.textContent = ''; return; }
        var box = document.createElement('div'); box.className = 'iz-txt';
        while (td.firstChild) box.appendChild(td.firstChild);
        btn.classList.add('has'); btn.title = 'Изоҳ: ' + matn;
        btn.onclick = function(e){
          e.stopPropagation();
          var och = !td.classList.contains('ochiq');
          // Бир вақтда фақат БИТТА изоҳ очиқ — пастдагиси юқоридагини ёпиб қўймасин (2026-11-30)
          document.querySelectorAll('.iz-td.ochiq').forEach(function(t){ t.classList.remove('ochiq'); });
          td.classList.toggle('ochiq', och);
        };
        td.appendChild(btn); td.appendChild(box);
      });
    });
  }
  document.addEventListener('click', function(e){
    if (e.target.closest && e.target.closest('.iz-td')) return;
    document.querySelectorAll('.iz-td.ochiq').forEach(function(t){ t.classList.remove('ochiq'); });
  });
  // -------- 📋 ҚАТОР ИЧИ — батафсил ёзув (2026-12-01) --------
  // Фойдаланувчи: «кунлик 150 шт 200 000 — кунликни босганда ичига кирсин, неча кун ишлатган,
  // нималарни қилган ҳаммаси кўринсин» (прораб сўровига ўхшаган жадвал). Қатор билан бирга
  // қоралама → занжир → тасдиқдан ўтади (LimitItem.tafsilot).
  var TF_TUR = [['material','Материал'],['labor','Иш ҳақи'],['machinery','Машина части'],['other','Кўзда тутилмаган']];
  function tfOqi(tr){ try { return JSON.parse(tr.dataset.tf || '[]') || []; } catch(e){ return []; } }
  function tfQ(tr, x){ return x.tf !== undefined ? x.tf : tfOqi(tr); }
  function tfManba(tr){
    if (tr._ybx){
      var yn = tr.querySelector('.yb-n');
      // 📋 — har bir bosqich egasi (narx-faqat ham) tahrirlaydi; tasdiqlangan (qulf) qator — yo'q (2026-12-04)
      var qulfQ = TAKLIF_QULF && tr._ybx.asl && QATOR_RUXSAT.indexOf(String(tr._ybx.asl)) < 0;
      return { x:tr._ybx, edit:!!(BLOK_EDIT && !qulfQ && (TAKLIF_NARX || (yn && !yn.disabled))), kuch:TAKLIF_NARX && !qulfQ,
               q:'.yb-q', p:'.yb-p', u:'.yb-u' };
    }
    if (!tr.classList.contains('ish')) return null;
    // Тасдиқланган (мавжуд) қатор: ПТО/админ ДАРҲОЛ сақлайди — занжирсиз (сумма ўзгармайди)
    // Тасдиқланган қатор ўзгармайди (2026-12-19): фақат админ ёки админ рухсат берган қатор
    var darhol = !!(CAN_EDIT && !WK_FAQAT_EGASI && tr.dataset.id && TF_URL && (!TF_QULF || tr.dataset.ruxsat === '1'));
    if (LIM_EDIT && tr.dataset.id){
      var x = limRow(tr), ln = tr.querySelector('.lim-n');
      if (x.tf === undefined) x.tf = tfOqi(tr);
      return { x:x, edit:!!(ln && !ln.disabled) || darhol, darhol:darhol, q:'.lim-q', p:'.lim-p', u:'.lim-u' };
    }
    return { x:{ tf:tfOqi(tr), name:tr.dataset.name, unit:tr.dataset.unit, kind:tr.dataset.kind,
                 vol:pf(tr.dataset.vol), price:pf(tr.dataset.price) }, edit:darhol, darhol:darhol };
  }
  function tfTugmalar(){
    document.querySelectorAll('#ljBody tr.ish, #ljBody tr.extra, #yangiBody tr.extra').forEach(function(tr){
      var c = tr.cells[1]; if (!c) return;
      var m = tfManba(tr), b = c.querySelector('.tf-btn');
      var n = m ? (m.x.tf || []).length : 0;
      if (!m || (!m.edit && !n)){ if (b) b.remove(); return; }
      if (!b){ b = document.createElement('button'); b.type = 'button'; b.className = 'tf-btn'; c.appendChild(b); }
      var t = n ? '📋 ' + n : '📋';
      if (b.textContent !== t) b.textContent = t;
      b.title = n ? 'Батафсил: ' + n + ' та ёзув (очиш)' : 'Ичига ёзиш (кунлик ишчилар, хўжалик материаллар, продукта ...)';
      b.classList.toggle('bor', !!n);
      if (m.q) [m.q, m.p, m.u].forEach(function(sl){
        var i = tr.querySelector(sl); if (!i || i.disabled) return;
        if (n){ i.readOnly = true; i.classList.add('tf-hisob'); i.title = '📋 ичидан ҳисобланади — ўзгартириш учун 📋 ни босинг'; }
        else if (i.classList.contains('tf-hisob')){ i.readOnly = false; i.classList.remove('tf-hisob'); i.title = ''; }
      });
    });
  }
  document.addEventListener('click', function(e){
    var b = e.target.closest && e.target.closest('.tf-btn'); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    var tr = b.closest('tr'), m = tr && tfManba(tr);
    if (m) tfOch(tr, m);
  });
  // 📋 ичи → асосий қатор (2026-12-01): бир хил бирлик — миқдор жами × ўртача нарх; аралаш — 1 компл × ЖАМИ
  function tfAsosiy(tr, m, rows){
    if (!rows.length || !m.q) return;
    var j = 0, q = 0, u0 = null, bir = true;
    rows.forEach(function(r){
      j += (r.qty || 0) * (r.price || 0); q += (r.qty || 0);
      var u = String(r.unit || '').trim().toLowerCase();
      if (u0 === null) u0 = u; else if (u !== u0) bir = false;
    });
    if (!(j > 0)) return;      // miqdor/narx yozilmagan — asosiy qator 0 bo'lib qolmasin
    var vol, narx, birl;
    var ortacha = (bir && q > 0 && u0) ? Math.round(j / q * 100) / 100 : 0;
    // O'rtacha narx tiyinigacha bo'linmasa — 1 компл × JAMI (server _tf_asosiy bilan bir xil, 2026-12-16)
    if (ortacha && Math.abs(Math.round(ortacha * q * 100) - Math.round(j * 100)) < 1){ vol = Math.round(q * 1000) / 1000; narx = ortacha; birl = String(rows[0].unit).trim(); }
    else { vol = 1; narx = Math.round(j * 100) / 100; birl = 'компл'; }
    [[m.u, birl, 'unit'], [m.q, vol, 'vol'], [m.p, narx, 'price']].forEach(function(pr){
      var i = tr.querySelector(pr[0]); if (!i || (i.disabled && !m.kuch)) return;
      if (String(i.value) === String(pr[1])) return;
      i.value = pr[1];
      if (i.disabled){ m.x[pr[2]] = pr[1]; taklifDirty = true; hisoblaKechik(50); }   // narx-faqat: miqdor/birlik 📋 dan
      else i.dispatchEvent(new Event('input', { bubbles:true }));
    });
  }
  function tfAvtoSaqla(tr){ return !!(TAKLIF_EDIT && tr._ybx && document.getElementById('btnReqSaqla')); }
  function tfOch(tr, m){
    var x = m.x, ed = m.edit;
    var rows = JSON.parse(JSON.stringify(x.tf || []));
    if (ed && !rows.length) for (var k = 0; k < 3; k++)
      rows.push({ kind:x.kind || 'material', name:'', note:'', unit:x.unit || '', qty:0, price:x.price || 0, sana:'' });
    var ov = document.createElement('div'); ov.className = 'tf-ov';
    ov.innerHTML = '<div class="tf-box" role="dialog" aria-modal="true">'+
      '<div class="tf-hd"><div><div class="tf-t">📋 '+esc(x.name || '')+'</div>'+
      '<div class="tf-sub">Асосий қатор: '+fmt(x.vol || 0)+' '+esc(x.unit || '')+' × '+fmt(x.price || 0)+' = <b>'+fmt((x.vol || 0) * (x.price || 0))+'</b>'+
      (ed ? ' · неча кун ишлатилгани, нима қилингани — шу ерда ёзилади' : '')+
      (m.darhol && !LIM_EDIT ? '<div class="tf-sub" style="color:#15803d;">✓ «Сақлаш» — дарҳол сақланади, асосий қатор суммаси шу ердаги ЖАМИдан ҳисобланади</div>' : '')+'</div></div>'+
      '<button type="button" class="tf-x" title="Ёпиш">✕</button></div>'+
      '<div class="tf-wrap"><table class="tf-tab"><thead><tr><th>Тури</th><th>Номи</th><th>Изоҳ (примечание)</th>'+
      '<th>Бирлик</th><th class="num">Миқдор</th><th class="num">Нархи</th><th class="num">Сумма</th>'+(ed ? '<th></th>' : '')+
      '</tr></thead><tbody></tbody></table></div>'+
      (ed ? '<button type="button" class="tf-add">+ Қатор қўшиш</button>' : '')+
      '<div class="tf-ft"><div class="tf-toifa"></div><div class="tf-jami"></div></div><div class="tf-fark"></div>'+
      '<div class="tf-btns">'+(ed ? ((!m.darhol || LIM_EDIT) ? '<span class="tf-avto">«Сақлаш»да асосий қатор ўзи ҳисобланади: бир хил бирлик — миқдор жами, аралаш — 1 компл × ЖАМИ'+
      (tfAvtoSaqla(tr) ? '. Таклиф серверга ДАРҲОЛ сақланади (жадвалдаги бошқа ўзгаришлар ҳам).' : '')+'</span>' : '')+
      '<button type="button" class="tf-ok">✓ Сақлаш</button>' : '<button type="button" class="tf-ok">Ёпиш</button>')+'</div></div>';
    document.body.appendChild(ov);
    var tb = ov.querySelector('tbody'), ozg = false;
    function turSel(v){ return '<select class="tf-k">'+TF_TUR.map(function(t){ return '<option value="'+t[0]+'"'+(t[0] === v ? ' selected' : '')+'>'+t[1]+'</option>'; }).join('')+'</select>'; }
    function turNom(v){ var t = TF_TUR.filter(function(z){ return z[0] === v; })[0]; return t ? t[1] : v; }
    function qator(r){
      var t = document.createElement('tr');
      if (ed) t.innerHTML = '<td>'+turSel(r.kind || 'material')+'</td>'+
        '<td><textarea class="tf-n" rows="1" placeholder="номи...">'+esc(r.name || '')+'</textarea></td>'+
        '<td><textarea class="tf-i" rows="1" placeholder="изоҳ (нима қилинган)...">'+esc(r.note || '')+'</textarea></td>'+
        '<td><input class="tf-u" value="'+esc(r.unit || '')+'" placeholder="бирлик"></td>'+
        '<td><input class="tf-q" type="number" min="0" step="0.001" value="'+(r.qty || '')+'" placeholder="0"></td>'+
        '<td><input class="tf-p" type="number" min="0" value="'+(r.price || '')+'" placeholder="0"></td>'+
        '<td class="num tf-s"></td>'+
        '<td><button type="button" class="tf-del" title="Ўчириш">×</button></td>';
      else t.innerHTML = '<td>'+esc(turNom(r.kind))+'</td><td>'+esc(r.name || '')+'</td><td class="tf-iz">'+esc(r.note || '')+'</td>'+
        '<td>'+esc(r.unit || '')+'</td><td class="num">'+fmt(r.qty || 0)+'</td><td class="num">'+fmt(r.price || 0)+'</td>'+
        '<td class="num"><b>'+fmt((r.qty || 0) * (r.price || 0))+'</b></td>';
      t.dataset.sana = r.sana || '';
      tb.appendChild(t);
      t.querySelectorAll('textarea.tf-i, textarea.tf-n').forEach(tfKengay);
      t.querySelectorAll('.tf-q, .tf-p').forEach(tfEn);
    }
    // Сон катта бўлса катак ЁНГА кенгаяди (рақамлар кесилмасин)
    function tfEn(i){ i.style.width = 'calc(' + Math.max(6, String(i.value || '').length + 1) + 'ch + 26px)'; }
    // Ustunlar kengligi o'zgarsa — hamma izoh/nom balandligi qayta hisoblanadi (matn kesilmasin)
    function tfBalandlik(){ tb.querySelectorAll('textarea.tf-i, textarea.tf-n').forEach(tfKengay); }
    // Изоҳ ёзилган сари ПАСТГА кенгаяди (2026-12-01, фойдаланувчи: «изоҳ қисми пастга қараб кенгайиши керак»)
    function tfKengay(i){ i.style.height = 'auto'; i.style.height = (i.scrollHeight + 2) + 'px'; }
    function oqi(){
      if (!ed) return rows;
      var out = [];
      tb.querySelectorAll('tr').forEach(function(t){
        var r = { kind:t.querySelector('.tf-k').value, name:t.querySelector('.tf-n').value.trim(),
                  note:t.querySelector('.tf-i').value.trim(), unit:t.querySelector('.tf-u').value.trim(),
                  qty:pf(t.querySelector('.tf-q').value), price:pf(t.querySelector('.tf-p').value),
                  sana:t.dataset.sana || '' };
        if (r.name || r.note || r.qty) out.push(r);
      });
      return out;
    }
    function jami(){
      var tz = {}, j = 0, jq = 0;
      if (ed) tb.querySelectorAll('tr').forEach(function(t){
        var sm = pf(t.querySelector('.tf-q').value) * pf(t.querySelector('.tf-p').value);
        t.querySelector('.tf-s').textContent = fmt(sm);
      });
      oqi().forEach(function(r){ var sm = (r.qty || 0) * (r.price || 0); j += sm; jq += (r.qty || 0); tz[r.kind] = (tz[r.kind] || 0) + sm; });
      ov.querySelector('.tf-toifa').innerHTML = 'Тоифа бўйича: '+TF_TUR.map(function(t){ return t[1]+' <b>'+fmt(tz[t[0]] || 0)+'</b>'; }).join(' · ');
      ov.querySelector('.tf-jami').innerHTML = 'Жами миқдор: <b>'+fmt(jq)+'</b> &nbsp; ЖАМИ: <b>'+fmt(j)+'</b>';
      var asos = (x.vol || 0) * (x.price || 0), fk = Math.round((j - asos) * 100) / 100;
      ov.querySelector('.tf-fark').textContent = (oqi().length && Math.abs(fk) >= 0.01)
        ? '⚠ Асосий қатор суммасидан фарқ: ' + (fk > 0 ? '+' : '') + fmt(fk) : '';
      return { j:j, jq:jq };
    }
    rows.forEach(qator);
    tfBalandlik();
    jami();
    function yop(){ ov.remove(); document.removeEventListener('keydown', esk); }
    function esk(e){ if (e.key === 'Escape') ov.querySelector('.tf-x').click(); }
    document.addEventListener('keydown', esk);
    tb.addEventListener('input', function(e){
      ozg = true;
      var c = e.target.classList;
      if (c.contains('tf-i') || c.contains('tf-n')) tfKengay(e.target);
      if (c.contains('tf-q') || c.contains('tf-p')) tfEn(e.target);
      tfBalandlik();
      jami();
    });
    tb.addEventListener('change', function(){ ozg = true; jami(); });
    tb.addEventListener('click', function(e){
      if (e.target.classList.contains('tf-del')){ e.target.closest('tr').remove(); ozg = true; jami(); }
    });
    var ad = ov.querySelector('.tf-add');
    if (ad) ad.onclick = function(){
      if (tb.querySelectorAll('tr').length >= TF_MAX){ alert('Битта қатор ичида кўпи билан ' + TF_MAX + ' та ёзув бўлади'); return; }
      qator({ kind:x.kind || 'material', unit:x.unit || '', price:x.price || 0 }); ozg = true;
      var ns = tb.querySelectorAll('.tf-n'); if (ns.length) ns[ns.length - 1].focus();
    };
    function saqla(){
      var yangi = oqi();
      if (m.darhol){
        // serverga darhol: qator ichi tasdiqlangan limitda ham saqlanadi
        fetch(TF_URL.replace(/\/0\/tafsilot\/$/, '/' + tr.dataset.id + '/tafsilot/'), {
          method:'POST', credentials:'same-origin',
          headers:{ 'Content-Type':'application/json', 'X-CSRFToken':CSRF_T },
          body:JSON.stringify({ tf:yangi })
        }).then(function(r){ return r.ok ? r.json() : Promise.reject(r.status); })
          .then(function(d){
            tr.dataset.tf = JSON.stringify(d.tf || []);
            if (limRows[tr.dataset.id]) limRows[tr.dataset.id].tf = d.tf || [];
            var a = d.asosiy;
            if (a && !LIM_EDIT && (pf(tr.dataset.vol) !== a.vol || pf(tr.dataset.price) !== a.price)){
              // asosiy qator serverda 📋 jamisidan yangilandi — summalar (blok/jami/qolgan) qayta chiqsin
              location.reload(); return;
            }
            if (a){ tr.dataset.vol = a.vol; tr.dataset.price = a.price; tr.dataset.unit = a.unit; }
            tfAsosiy(tr, m, d.tf || []);       // tahrir rejimida (admin ruxsati) — inputlar ham
            if (limRows[tr.dataset.id] && a){ var lr = limRows[tr.dataset.id]; lr.vol = a.vol; lr.price = a.price; lr.unit = a.unit; }
            autoSaqla(); hisobla();
          })
          .catch(function(){ alert('⛔ Батафсил сақланмади — интернет ёки ҳуқуқни текширинг.'); });
        return;
      }
      x.tf = yangi;
      tfAsosiy(tr, m, yangi);
      taklifDirty = true; autoSaqla(); hisobla();
      // Zanjirdagi taklif / qoralama qatori (2026-12-14, foydalanuvchi: «✓ Сақлаш bosilganda taklif serverga ham
      // avtomatik saqlansin»): «Таклифни сақлаш» o'zi bosiladi — yangi narx va summa darhol serverda
      if (tfAvtoSaqla(tr)) setTimeout(taklifSaqla, 0);
    }
    ov.querySelector('.tf-x').onclick = function(){
      if (ed && ozg && !confirm('Батафсилда сақланмаган ўзгариш бор — сақламасдан ёпамизми?')) return;
      yop();
    };
    ov.querySelector('.tf-ok').onclick = function(){ if (ed) saqla(); yop(); };
    var f0 = ov.querySelector('.tf-n'); if (f0) f0.focus();
  }

  function hisobla(){
    sarlKengayHammasi();   // qayta chizilgan blok sarlavhalari ham nomiga qarab kengaysin
    izohUstun();
    tfTugmalar();
    if (hisoblaT){ clearTimeout(hisoblaT); hisoblaT = null; }
    var errs = [];
    var warns = [];
    var edit = tahrirmi();
    var gT=0,gF=0,gL=0,gW=0;
    var sT=0,sF=0,sL=0,sW=0,nrk=0, sJ=0,pJ=0,gJ=0;   // *J — tasdiqlanmagan (жараёнда) summa
    var body = document.getElementById('ljBody');
    var toliqN = 0, lastToliq = false;
    var sorN = 0, lastSor = false;   // «Фақат сўралганлар»: шу ҳафтада миқдори бор қаторлар
    var curBolim = '', sAv = 0;    // жорий блок ва унинг шу ҳафтадаги аванслари
    var pT=0,pF=0,pL=0,pW=0;       // асосий блок (блокчалар йиғиндиси)
    Array.prototype.forEach.call(body.rows, function(tr){
      if (tr.classList.contains('pblock')){ pT=0;pF=0;pL=0;pW=0;pJ=0; return; }
      if (tr.classList.contains('psubtotal')){
        setT(tr.querySelector('.p-total'), fmt(pT)); setT(tr.querySelector('.p-fsum'), fmt(pF - pJ));
        setT(tr.querySelector('.p-lsum'), fmt(pL)); setT(tr.querySelector('.p-wsum'), fmt(pW));
        return;
      }
      if (tr.classList.contains('block')){ sT=0;sF=0;sL=0;sW=0;sJ=0; nrk=0; lastToliq = false; curBolim = tr.dataset.bolim||''; sAv = 0; return; }
      if (tr.classList.contains('avans')){
        var a = tr._av || {}; var as = a.sum||0;
        sW += as; gW += as; sAv += as;
        tr.classList.toggle('row-err', false);
        if (as > 0 && a.qator){
          // қаторга боғланган аванс: қатор лимити − бажарилган − аванс
          // (ёпиқ ҳафтада AV_FAKT шу ҳафтани ҳам ўз ичига олади — жорий қўшилмайди)
          var qtr = document.querySelector('#ljBody tr.ish[data-id="'+a.qator+'"]');
          if (qtr){
            var qT = rowVol(qtr)*rowPrice(qtr), qF = pf(qtr.dataset.fsum);
            if (LIM_EDIT && qtr.dataset.id){ var qx = limRow(qtr); qF = pf(qtr.dataset.ws) + (qx.bs||0); }
            var qW = edit ? rowWeek(qtr).s : 0;
            var qAv = avOldin(curBolim, a.qator) + (edit ? avJoriyQator(a.qator) : 0);
            var qol = qT - qF - qW - qAv;
            setT(tr.querySelector('.av-qol'), fmt(qol));
            tr.querySelector('.av-qol').style.color = qol < -0.5 ? '#b91c1c' : '';
          }
        }
        return;
      }
      if (tr.classList.contains('split')){ tr.classList.toggle('toliq', lastToliq); tr.classList.toggle('soralgan', lastSor); return; }
      if (tr.classList.contains('ish')){
        if (rowDel(tr)) return;
        var vol=rowVol(tr), price=rowPrice(tr), fs=pf(tr.dataset.fsum), fq=pf(tr.dataset.fqty);
        lastToliq = vol > 0 && (vol - fq) <= 0.0005;
        tr.classList.toggle('toliq', lastToliq);
        if (lastToliq) toliqN++;
        if (LIM_EDIT && tr.dataset.id){ var lx0 = limRow(tr); fq = pf(tr.dataset.wq) + (lx0.bq||0); fs = pf(tr.dataset.ws) + (lx0.bs||0); }
        var w = rowWeek(tr);
        lastSor = w.q > 0.0001 || Math.abs(w.s) > 0.0001;
        tr.classList.toggle('soralgan', lastSor);
        if (lastSor) sorN++;
        // Жорий (таҳрирланаётган) ҳафта қиймати Бажарилганга ЖОНЛИ қўшилади
        var fqJ = fq + (edit ? w.q : 0), fsJ = fs + (edit ? w.s : 0);
        // Умумий таҳрирланса — Сумма ва Қолган жонли янгиланади
        setT(tr.querySelector('.c-total'), fmt(vol*price));
        var jsR = LIM_EDIT ? 0 : bajCell(tr, fqJ, fsJ);
        setT(tr.querySelector('.c-lqty'), fmt(vol-fqJ));
        setT(tr.querySelector('.c-lsum'), fmt(vol*price-fsJ));
        if (qatorTuri(tr) !== 'avans'){ sT+=vol*price; sF+=fsJ; sL+=vol*price-fsJ; gT+=vol*price; gF+=fsJ; gL+=vol*price-fsJ; sJ+=jsR; gJ+=jsR; }
        sW+=w.s; gW+=w.s;
        tr.classList.remove('row-err'); tr.classList.remove('row-warn');
        nrk++; var rn = tr.querySelector('.rn'); setT(rn, nrk);
        // Бажарилган умумийдан ортиқ (лимитдан ошиб бўлган) — ОГОҲЛАНТИРИШ,
        // сақлашни блокламайди: бу ЭСКИ тасдиқлар оқибати, янги сўров айби эмас
        if (vol < fq - 0.001){
          warns.push('"'+tr.dataset.name+'"'+(tr.dataset.bolim?(' ('+tr.dataset.bolim+')'):'')+': бажарилган ('+fmt(fq)+') умумийдан ('+fmt(vol)+') ортиқ — лимитдан '+fmt(fq-vol)+' '+tr.dataset.unit+' ошиб бўлган. Умумий объёмни тўғриланг ёки бажарилганни текширинг.');
          tr.classList.add('row-warn');
          setT(rn, nrk+' ⚠');
        }
        if (LIM_EDIT){
          var lx = limRow(tr);
          if (!(lx.name||'').trim()){ errs.push('Умумий қатор: иш номи ўчирилган (бўш) — ёзинг ёки қаторни ✕ билан ўчиринг'); tr.classList.add('row-err'); }
          if (vol < 0 || price < 0){ errs.push('«'+lx.name+'»: объём/нарх манфий бўлмасин'); tr.classList.add('row-err'); }
        }
        if (edit){
          var lq = vol-fq;
          var xatoBor = false;
          if (qatorTuri(tr) === 'avans'){
            // Аванс — СУММА бўйича чегара (бўлиб-бўлиб берилади, миқдор 1 бўлса ҳам)
            var ls = vol*price - fs;
            if (w.s > 0.0001 && w.s > ls + 0.5){
              errs.push('"'+tr.dataset.name+'" (аванс): сўралган сумма '+fmt(w.s)+' — қолган '+fmt(ls)+' дан ортиқ');
              xatoBor = true;
            }
          } else if (w.q > 0.0001 && w.q > lq + 0.001){
            errs.push('"'+tr.dataset.name+'"'+(tr.dataset.bolim?(' ('+tr.dataset.bolim+')'):'')+': сўралган '+fmt(w.q)+' '+tr.dataset.unit+' — қолган '+fmt(lq)+' дан ортиқ');
            xatoBor = true;
          } else if (w.s > 0.0001 && price > 0 && fsJ > vol*price + 0.5){
            // Қатор суммаси (2026-11-26): нарх қиммат бўлса хато эмас, лекин қатор ўз умумий суммасидан ошмасин
            errs.push('"'+tr.dataset.name+'"'+(tr.dataset.bolim?(' ('+tr.dataset.bolim+')'):'')+': қатор суммаси '+fmt(vol*price)+' — бажарилган (шу ҳафта билан) '+fmt(fsJ)+', '+fmt(fsJ - vol*price)+' ортиқ. Кўпи билан '+fmt(Math.max(vol*price - fs, 0))+' ёзиш мумкин');
            xatoBor = true;
          }
          // Қаторга боғланган АВАНС: бажарилган + сўралган + аванс ≤ қатор лимити (дастур ўзи айиради)
          if (tr.dataset.id){
            var avR = avOldin(tr.dataset.bolim||'', tr.dataset.id) + avJoriyQator(tr.dataset.id);
            if (avR > 0 && fsJ + avR > vol*price + 0.5){
              errs.push('"'+tr.dataset.name+'": аванс '+fmt(avR)+' берилган — бажарилган + сўралган + аванс ('+fmt(fsJ + avR)+') қатор лимитидан ('+fmt(vol*price)+') ортиқ. Кўпи билан '+fmt(Math.max(vol*price - fs - avR, 0))+' ёзиш мумкин');
              xatoBor = true;
            }
          }
          var iq=tr.querySelector('.in-q'), ip=tr.querySelector('.in-p');
          // Нарх мажбурий ЭМАС (2026-11-21): материал складдан, техника ўзимизники бўлиши мумкин —
          // фақат сони ёзилади, нарх 0. Манфий нарх эса хато.
          if (ip && pf(ip.value) < 0){ errs.push('"'+tr.dataset.name+'": нарх манфий бўлмасин'); xatoBor = true; }
          (bolaklar[tr.dataset.key]||[]).forEach(function(b){
            if ((b.price||0) < 0){ errs.push('"'+tr.dataset.name+'" (бўлак): нарх манфий бўлмасин'); xatoBor = true; }
          });
          if (xatoBor){ tr.classList.add('row-err'); setT(rn, nrk+' ⛔'); }
        }
        return;
      }
      if (tr.classList.contains('extra')){
        if (tr._ybx){
          // mavjud blok ichiga qo'shilgan YANGI limit qatori — blok yakuniga kiradi
          nrk++; tr.cells[0].textContent = nrk;
          var yx = tr._ybx, ys = (yx.vol||0)*(yx.price||0), yf = (yx.fs||0)+(yx.bs||0)+(edit ? (yx.wq||0)*((yx.wp||0)||(yx.price||0)) : 0);
          sT += ys; sF += yf; sL += ys - yf; sW += (yx.wq||0)*((yx.wp||0)||(yx.price||0));
          return;
        }
        // blok ichiga qo'shilgan yangi ish — blok yakunining hafta summasiga kiradi
        var xx = extralar[+tr.dataset.ei];
        if (xx) sW += (xx.qty||0)*(xx.price||0);
        return;
      }
      if (tr.classList.contains('subtotal')){
        pT += sT; pF += sF; pL += sL; pW += sW; pJ += sJ;
        setT(tr.querySelector('.s-total'), fmt(sT));
        setT(tr.querySelector('.s-fsum'), fmt(sF - sJ));
        setT(tr.querySelector('.s-lsum'), fmt(sL));
        setT(tr.querySelector('.s-wsum'), fmt(sW));
        // БЛОК АВАНС НАЗОРАТИ: бажарилган (+ шу ҳафта сўралган) + аванс ≤ блок лимити
        var avAll = avBlokOldin(curBolim) + (edit ? sAv : 0);   // ёпиқ ҳафта AV_FAKT ичида — қайта қўшилмайди
        var sav = tr.querySelector('.s-av');
        tr.classList.remove('row-err');
        if (avAll > 0){
          var qolAv = sT - sF - avAll;
          setT(sav, 'аванс жами ' + fmt(avAll) + ' · аванс билан қолган ' + fmt(qolAv) + '  ');
          sav.style.cssText = 'font-weight:400; font-size:11px; color:' + (qolAv < -0.5 ? '#b91c1c' : '#0f766e') + '; margin-right:8px;';
          // блокка боғланган аванс қаторларининг «қолган» катаги
          var tpr = tr.previousElementSibling;
          while (tpr && tpr.classList.contains('avans')){
            if (!(tpr._av||{}).qator){ setT(tpr.querySelector('.av-qol'), fmt(qolAv)); tpr.querySelector('.av-qol').style.color = qolAv < -0.5 ? '#b91c1c' : ''; }
            tpr = tpr.previousElementSibling;
          }
          if (edit && qolAv < -0.5){
            errs.push('«'+(curBolim||'Бўлимсиз')+'» блоки: аванс '+fmt(avAll)+' билан бажарилган + сўралган ('+fmt(sF + avAll)+') блок лимитидан ('+fmt(sT)+') '+fmt(-qolAv)+' ортиқ — кўпи билан '+fmt(Math.max(sT - (sF - (sW - sAv)) - avAll, 0))+' ёзиш мумкин');
            tr.classList.add('row-err');
          }
        } else setT(sav, '');
      }
    });
    // Yangi (saqlanmagan) limit bloklari — Умумий ва Қолганга qo'shiladi
    yangiBloklar.forEach(function(blk, bi){
      var blkNomi = blkBolim(blk).trim() || (TAKLIF_EDIT ? 'Бўлимсиз' : 'Янги блок');
      var toldirilgan = false;
      var bT=0, bF=0, bW=0;
      var wEditB = tahrirmi();
      blk.rows.forEach(function(x){
        var wnarx = (x.wp||0) || (x.price||0);
        // joriy hafta — Бажарилганга jonli
        var s0 = (x.vol||0)*(x.price||0), f0 = (x.fs||0) + (x.bs||0) + (wEditB ? (x.wq||0)*wnarx : 0),
            fq0 = (x.fq||0) + (x.bq||0) + (wEditB ? (x.wq||0) : 0);
        if ((x.kind||'material') !== 'avans'){ gT += s0; gF += f0; gL += s0 - f0; bT += s0; bF += f0; }
        gW += (x.wq||0) * wnarx;
        bW += (x.wq||0) * wnarx;
        if ((x.name||'').trim() && (x.vol||0) < fq0 - 0.001)
          warns.push('"'+x.name+'"'+(blk.bolim?(' ('+blk.bolim+')'):'')+': бажарилган ('+fmt(fq0)+') умумийдан ('+fmt(x.vol||0)+') ортиқ.');
        if ((x.bq||0) < 0 || (x.bs||0) < 0) errs.push('«'+(x.name||blkNomi)+'»: бажарилган қисми манфий бўлмасин');
        if ((x.vol||0)>0 || (x.wq||0)>0 || (x.name||'').trim()) toldirilgan = true;
        if ((x.vol||0) < 0 || (x.price||0) < 0)
          errs.push('«'+(x.name||blkNomi)+'»: объём/нарх манфий бўлмасин');
        if (((x.vol||0)>0 || (x.wq||0)>0) && !(x.name||'').trim())
          errs.push('«'+blkNomi+'» блоки: иш номи ёзилмаган');
        // Умумий НАРХ мажбурий ЭМАС — занжирда СНАБЖЕНИЕ нархлайди
        if ((x.wp||0) < 0) errs.push('«'+(x.name||blkNomi)+'» (ҳафталик): нарх манфий бўлмасин');   // нарх 0 — мумкин (склад / ўз техникаси)
        if ((x.wq||0)>0 && (x.vol||0)>0){
          if ((x.kind||'material') === 'avans'){
            if ((x.wq||0)*wnarx > (x.vol||0)*(x.price||0)+0.5) errs.push('«'+(x.name||blkNomi)+'» (аванс): ҳафталик сумма '+fmt((x.wq||0)*wnarx)+' — умумий '+fmt((x.vol||0)*(x.price||0))+' дан ортиқ');
          } else if ((x.wq||0) > (x.vol||0)+0.001){
            // Тасдиқланган (амалдаги) лимитда бор қатор: ҳафталик серверда АМАЛДАГИ лимит бўйича
            // текширилади — қоралама объёми кам бўлса фақат ОГОҲЛАНТИРИШ (ҳафта сақланади), 2026-10-26
            if (x.asl) warns.push('«'+(x.name||blkNomi)+'»: ҳафталик '+fmt(x.wq)+' — қораламадаги умумий '+fmt(x.vol)+' дан ортиқ. Қоралама объёмини тўғриланг (ҳафта амалдаги лимит бўйича сақланади).');
            else errs.push('«'+(x.name||blkNomi)+'»: ҳафталик '+fmt(x.wq)+' — умумий '+fmt(x.vol)+' дан ортиқ');
          }
        }
      });
      // Taklif tahririda bo'limsiz blok ruxsat («Бўлимсиз қаторлар» — eski ma'lumot)
      if (toldirilgan && !blkBolim(blk).trim() && !TAKLIF_EDIT && blk.ichida === undefined)
        errs.push('Янги блокнинг БЎЛИМ НОМИ ёзилмаган (сариқ қатордаги биринчи катак)');
      var sb2 = ybSubs[bi];
      if (sb2){
        sb2.querySelector('.s-total').textContent = fmt(bT);
        sb2.querySelector('.s-fsum').textContent = fmt(bF);
        sb2.querySelector('.s-lsum').textContent = fmt(bT-bF);
        sb2.querySelector('.s-wsum').textContent = fmt(bW);
      }
    });
    // TAKLIF/QORALAMA qatorlari (2026-12-14, foydalanuvchi: «тўлиқ бажарилганга ўтганлар умумий лимитга янги нарса
    // қўшаётганимда кўринмаслиги керак, қайси ҳафтада ўтказган бўлсам ўша ҳафталикда кўринсин»): oldingi haftalarda
    // to'liq olingan qator — «тўлиқ»; «Яшириш»da faqat shu haftada so'ralgan bo'lsa ko'rinadi
    document.querySelectorAll('#yangiBody tr.extra, #ljBody tr.extra').forEach(function(tr){
      var x = tr._ybx; if (!x) return;
      // O'zgarish izohi maydoni — faqat shu oynada o'zgargan / qo'shilgan qatorda (zanjirda)
      tr.classList.toggle('oiz-kerak', !!(C.TAKLIF_ZANJIR && TAKLIF_EDIT &&
        (x._o === undefined || farqIz(x) !== x._o || JSON.stringify(x.tf || []) !== x._tf0)));
      var t = (x.vol||0) > 0 && (x.vol||0) - (x.fq||0) - (x.bq||0) <= 0.0005;
      tr.classList.toggle('toliq', t);
      tr.classList.toggle('soralgan', (x.wq||0) > 0.0001);
      if (t) toliqN++;
    });
    extralar.forEach(function(x, i){
      gW += (x.qty||0)*(x.price||0);
      if (edit){
        var r = document.querySelector('tr.extra[data-ei="'+i+'"]');
        if (r) r.classList.remove('row-err');
        var xb = false;
        if ((x.qty||0)>0 && !(x.name||'').trim()){ errs.push('Лимитда йўқ иш: номи ёзилмаган'); xb=true; }
        if ((x.price||0) < 0){ errs.push('"'+(x.name||'янги иш')+'": нарх манфий бўлмасин'); xb=true; }   // нарх 0 — мумкин
        if (xb && r) r.classList.add('row-err');
      }
    });
    var tN = document.getElementById('lhToliqN'); if (tN) setT(tN, toliqN);
    (function(){   // блокда тўлиқ олинган қатор йўқ бўлса — «Фақат тўлиқ» режимида блок сарлавҳаси ва якуни ҳам яширилади
      var blk = [], bor = false;
      function yop(){ blk.forEach(function(t){ t.classList.toggle('toliq-yoq', !bor); }); blk = []; bor = false; }
      [body, document.getElementById('yangiBody')].forEach(function(tb){
        if (!tb) return;
        Array.prototype.forEach.call(tb.rows, function(tr){
          if (tr.classList.contains('block')){ yop(); blk.push(tr); return; }
          if (tr.classList.contains('subtotal')){ blk.push(tr); return; }
          if ((tr.classList.contains('ish') && !rowDel(tr) || tr.classList.contains('extra')) && tr.classList.contains('toliq')) bor = true;
        });
        yop();
      });
      otaGuruhlar().forEach(function(g){
        var yoq = !g.bloklar.some(function(b){ return !b.classList.contains('toliq-yoq'); });
        g.p.classList.toggle('toliq-yoq', yoq); if (g.s) g.s.classList.toggle('toliq-yoq', yoq);
      });
      var wrp = document.getElementById('jadvalWrap'); if (wrp) wrp.classList.toggle('toliq-nol', toliqN === 0);
    })();
    (function(){   // «Фақат сўралганлар»: ҳамма бўлимлар — оддий қаторлар, ТАКЛИФ/ҚОРАЛАМА қаторлари (yangiBody,
      // x.wq), «лимитда йўқ» ишлар; сўралган қатори йўқ блок сарлавҳаси/якуни/«+ Қатор» ҳам яширилади
      var blk = [], bor = false, jami = 0;
      function yop(){ blk.forEach(function(t){ t.classList.toggle('sor-yoq', !bor); }); blk = []; bor = false; }
      ['ljBody', 'yangiBody', 'boshqaBody'].forEach(function(id){
        var tb = document.getElementById(id); if (!tb) return;
        Array.prototype.forEach.call(tb.rows, function(tr){
          var c = tr.classList;
          if (c.contains('block') || c.contains('exhdr') || c.contains('pblock')){ yop(); blk.push(tr); return; }
          if (c.contains('subtotal') || c.contains('yb-addrow') || c.contains('lim-addrow')){ blk.push(tr); return; }
          var s = false;
          if (c.contains('ish')) s = c.contains('soralgan') && !rowDel(tr);
          else if (c.contains('extra')){
            s = tr._ybx ? ((tr._ybx.wq||0) > 0.0001) : (tr.dataset.ei !== undefined);   // лимитда йўқ иш — доим сўров
            c.toggle('soralgan', s);
          } else if (c.contains('avans')) s = ((tr._av||{}).sum||0) > 0;
          if (s){ bor = true; jami++; }
        });
        yop();
      });
      otaGuruhlar().forEach(function(g){
        var yoq = !g.bloklar.some(function(b){ return !b.classList.contains('sor-yoq'); });
        g.p.classList.toggle('sor-yoq', yoq); if (g.s) g.s.classList.toggle('sor-yoq', yoq);
      });
      var wrp = document.getElementById('jadvalWrap');
      if (wrp) wrp.classList.toggle('sor-nol', jami === 0);
    })();
    farqBelgila();
    setT(document.getElementById('gTotal'), fmt(gT));
    setT(document.getElementById('gFsum'), fmt(gF - gJ));
    setT(document.getElementById('gLsum'), fmt(gL));
    setT(document.getElementById('gWsum'), fmt(gW));
    var panel = document.getElementById('ljErr'), list = document.getElementById('ljErrList'), ok = document.getElementById('ljOk');
    list.innerHTML='';
    // --- Бир блокда бир хил номли қаторлар ---
    (function(){
      var sanoq = {}, nomlar = {}, tahrir = {};
      function qosh(nom, bolim, kind, tahrirlanadi){
        var k = wkKey(nom, bolim, kind);
        if (!(nom||'').trim()) return;
        sanoq[k] = (sanoq[k]||0) + 1; nomlar[k] = [nom, bolim]; if (tahrirlanadi) tahrir[k] = true;
      }
      ishRows().forEach(function(tr){
        if (rowDel(tr)) return;
        if (LIM_EDIT && tr.dataset.id){ var lx = limRow(tr); qosh(lx.name, tr.dataset.bolim, lx.kind || tr.dataset.kind, true); }
        else qosh(tr.dataset.name, tr.dataset.bolim, tr.dataset.kind, false);
      });
      yangiBloklar.forEach(function(blk){ blk.rows.forEach(function(x){ qosh(x.name, blkBolim(blk), x.kind || 'material', true); }); });
      Object.keys(sanoq).forEach(function(k){
        if (sanoq[k] < 2) return;
        var n = nomlar[k], matn = '«'+n[0]+'» номи «'+(n[1]||'Бўлимсиз')+'» блокида '+sanoq[k]+' марта — ҳафталик фақат биринчи қаторга ёзилади. Бошқа иш бўлса номини фарқланг (масалан: «'+n[0]+' — дюбель 150»).';
        if (tahrir[k]) errs.push(matn); else warns.push(matn);
      });
    })();
    window._ljErr = errs.length>0;
    if (errs.length){
      setT(document.getElementById('ljErrHdr'), '⛔ '+errs.length+' та хато');
      errs.forEach(function(e){ var li=document.createElement('li'); li.textContent=e; list.appendChild(li); });
      panel.classList.add('show'); ok.classList.remove('show');
    } else { panel.classList.remove('show'); if ((edit || TAKLIF_EDIT) && !warns.length) ok.classList.add('show'); else ok.classList.remove('show'); }
    // Огоҳлантиришлар (сариқ) — сақлашни БЛОКЛАМАЙДИ
    var wp = document.getElementById('ljWarn'), wl = document.getElementById('ljWarnList');
    if (wp){
      wl.innerHTML='';
      if (warns.length){
        setT(document.getElementById('ljWarnHdr'), '⚠ '+warns.length+' та огоҳлантириш (лимитдан ошиб бўлган)');
        warns.forEach(function(e){ var li=document.createElement('li'); li.textContent=e; wl.appendChild(li); });
        wp.classList.add('show');
      } else wp.classList.remove('show');
    }
    var sb = document.getElementById('sanaBox');
    if (sb) sb.style.display = edit ? 'flex' : 'none';
    var hR = haftaTop(sel), ruxsatRejim = !!(hR && hR.ruxsat && hR.status !== 'draft');
    ['btnSaqla','btnYopish'].forEach(function(id){
      var b = document.getElementById(id); if (!b) return;
      var mumkin = edit && !(id==='btnYopish' && ruxsatRejim);
      b.disabled = !mumkin;
      b.title = mumkin ? (id==='btnSaqla' ? 'Ҳафта қоралама бўлиб сизда қолади — кейинги фойдаланувчига ўтмайди' : 'Ҳафта ёпилади ва занжирга кетади')
                       : (ruxsatRejim ? 'Рухсат режимида фақат «Сақлаш» — ҳафта ҳолати ўзгармайди' : 'Бу ҳафта қулф — янги ҳафта учун «+ Янги ҳафта» табини танланг');
    });
    var wkHint = document.getElementById('wkFtHint');
    if (wkHint) wkHint.textContent = edit
      ? (WK_QOSH && !ruxsatRejim ? 'Сақлаш: ҳафта қоралама бўлиб сизда қолади. Юбориш — чапдаги «Умумий лимит» картасида, ҳафталик у билан БИРГА ўтади.'
       : PAKET_REJIM && !ruxsatRejim ? 'Сақлаш ва юбориш чапдаги «Умумий лимит» картасида — ҳафталик у билан БИРГА сақланади ва юборилади.' : ruxsatRejim ? 'Рухсат бир марталик: «Сақлаш» — ўзгаришлар ёзилади, ҳафта ҳолати ўзгармайди, рухсат ёпилади.'
                     : (document.getElementById('btnSaqla') ? 'Сақлаш: ҳафта қоралама бўлиб сизда қолади (кейинги фойдаланувчига ўтмайди).' : 'Сақлаш — чапдаги «Таклифни сақлаш» (умумий ва ҳафталик бирга сақланади).')
                       + ' Юбориш: ҳафта ёпилади ва ўз занжирига алоҳида кетади — снабжения → ПТО хулосаси → директор → проверчик → админ.')
      : 'Бу ҳафта қулф. Янги ҳафта киритиш учун «+ Янги ҳафта» табини танланг.';
    // Eski (tasdiqlangan) hafta tabida yangi qator qo'shilmaydi — ish nomlari «+ Янги ҳафта»da
    var eskiTab = !yangiIshmi(haftaTop(sel)) && sel !== 'yangi';
    document.querySelectorAll('#ljBody tr.lim-addrow').forEach(function(b){ b.style.display = ((LIM_EDIT || LIM_QOSH) && !eskiTab) ? '' : 'none'; });
    var bLim0 = document.getElementById('btnLimYubor');
    if (bLim0) bLim0.style.display = (LIM_EDIT || LIM_QOSH) ? '' : 'none';
    var bLimZ0 = document.getElementById('btnLimZanjir');
    if (bLimZ0) bLimZ0.style.display = LIM_EDIT ? '' : 'none';
    hammaRaqamKengay();
    ljQidirla();
    autoSaqla();
  }

  document.getElementById('ljBody').addEventListener('keydown', function(e){
    if (e.key === 'Enter' && (e.target.classList.contains('lim-n') || e.target.classList.contains('yb-n'))) e.preventDefault();
  });
  // EXCEL KABI (2026-12-05, foydalanuvchi: «пастга босганда нархлар ўзгариб кетаяпти»): raqam/matn katagida
  // ↑/↓ (va Enter) qiymatni O'ZGARTIRMAYDI — yuqori/pastki qatordagi XUDDI SHU katakka o'tadi
  function ljQoshniKatak(inp, yon){
    var td = inp.closest('td'), tr = inp.closest('tr'), tbl = document.getElementById('ljTbl');
    if (!td || !tr || !tbl) return null;
    var cls = Array.prototype.filter.call(inp.classList, function(c){ return c !== 'wkin' && c !== 'kichik' && c !== 'tx'; })[0];
    // butun jadval bo'ylab (ljBody, yangiBody — yangi bloklar, boshqaBody — limitda yo'q ishlar)
    var qatorlar = tbl.tBodies.length ? [].concat.apply([], Array.prototype.map.call(tbl.tBodies, function(b){ return Array.prototype.slice.call(b.rows); })) : [];
    var i0 = qatorlar.indexOf(tr), r = qatorlar[i0 + yon];
    while (r){
      if (r.offsetParent !== null){
        var cand = cls ? r.querySelector('input.' + cls) : null;
        if (!cand){ var c2 = r.cells[td.cellIndex]; cand = c2 ? c2.querySelector('input') : null; }
        if (cand && !cand.disabled && !cand.readOnly && cand.offsetParent !== null) return cand;
      }
      i0 += yon; r = qatorlar[i0 + yon];
    }
    return null;
  }
  document.getElementById('ljTbl').addEventListener('keydown', function(e){
    var t = e.target;
    if (t.tagName !== 'INPUT' || e.altKey || e.ctrlKey || e.metaKey) return;
    var ty = (t.type || 'text').toLowerCase();
    if (ty !== 'number' && ty !== 'text') return;
    var yon = e.key === 'ArrowDown' || (e.key === 'Enter' && !e.shiftKey) ? 1 : (e.key === 'ArrowUp' || (e.key === 'Enter' && e.shiftKey) ? -1 : 0);
    if (!yon) return;
    if (ty === 'number' || e.key === 'Enter' || e.key === 'ArrowDown' || e.key === 'ArrowUp') e.preventDefault();   // ±1 qadam yo'q
    var n = ljQoshniKatak(t, yon);
    if (n){ n.focus(); try { n.select(); } catch(_){} }
  }, true);
  // Sichqoncha g'ildiragi raqam katagini o'zgartirmasin — sahifa aylanadi
  document.getElementById('ljTbl').addEventListener('wheel', function(e){
    var t = e.target;
    if (t.tagName === 'INPUT' && t.type === 'number' && document.activeElement === t) t.blur();
  }, { passive: true });
  document.getElementById('ljBody').addEventListener('input', function(e){
    var c = e.target.classList;
    if (c.contains('lim-n') || c.contains('yb-n')){ if (e.target.value.indexOf('\n') >= 0) e.target.value = e.target.value.replace(/\n/g, ' '); izohKengay(e.target); }
    if (c.contains('in-i') || c.contains('ex-i') || c.contains('lim-i')) izohKengay(e.target);
    var tr = e.target.closest('tr.ish');
    if (tr && LIM_EDIT && tr.dataset.id){
      var x = limRow(tr);
      if (c.contains('lim-n')){ x.name = e.target.value; if (tr._turKorinish) tr._turKorinish();
        if (pf(tr.dataset.fqty) > 0 && !tr._nomOgoh){ tr._nomOgoh = true; alert('Бу қатор бўйича бажарилган иш бор. Номини ўзгартирсангиз, ҳафталик тарихи янги номга ўтказилади.'); } }
      else if (c.contains('lim-u')){ x.unit = e.target.value; tr.querySelector('.c-wb').textContent = x.unit; }
      else if (c.contains('lim-i')) x.izoh = e.target.value;
      else if (c.contains('lim-k')) x.kind = e.target.value;
      else if (c.contains('lim-q')) x.vol = pf(e.target.value);
      else if (c.contains('lim-p')) x.price = pf(e.target.value);
      else if (c.contains('lim-bq')){
        // Yozilgan son — ЖАМИ; haftaliklar (server) ayirilib qo'lda qism saqlanadi
        x.bq = Math.max(0, pf(e.target.value) - pf(tr.dataset.wq));
        if (!x.bsQolda){ x.bs = Math.round(x.bq * (x.price||0) * 100) / 100; var bsI = tr.querySelector('.lim-bs'); if (bsI) bsI.value = (x.bs + pf(tr.dataset.ws)) || ''; } }
      else if (c.contains('lim-bs')){ x.bs = Math.max(0, pf(e.target.value) - pf(tr.dataset.ws)); x.bsQolda = true; }
    }
    if (c.contains('lim-n') || c.contains('lim-u') || c.contains('lim-i') || c.contains('in-i')) hisoblaKechik(350);
    else if (c.contains('in-q') || c.contains('in-p') || c.contains('lim-q') || c.contains('lim-p') ||
        c.contains('lim-k') || c.contains('lim-bq') || c.contains('lim-bs')) hisoblaKechik(120);
  });
  document.getElementById('ljBody').addEventListener('change', function(e){
    var c = e.target.classList;
    if (c.contains('lim-n') || c.contains('lim-u') || c.contains('lim-i') || c.contains('in-i') || c.contains('in-q') || c.contains('in-p') ||
        c.contains('lim-q') || c.contains('lim-p') || c.contains('lim-k') || c.contains('lim-bq') || c.contains('lim-bs')) hisobla();
  });
  // Mavjud blok ichiga «+ Қатор» — янги қатор ШУ блокнинг охирида пайдо бўлади
  document.getElementById('ljBody').addEventListener('click', function(e){
    if (e.target.classList.contains('lim-addblok')){ keyinBlokQosh(e.target.closest('tr.lim-addrow').dataset.bolim); return; }
    if (e.target.classList.contains('lim-addblokcha')){
      var b0 = e.target.closest('tr.lim-addrow').dataset.bolim;
      if (!blokOta(b0)){ alert('Блокча фақат номли блок ичида очилади. Аввал блокка ном беринг.'); return; }
      keyinBlokQosh(b0, blokOta(b0) + BLOKCHA); return;
    }
    if (!e.target.classList.contains('lim-addqator')) return;
    if (!(LIM_EDIT || LIM_QOSH)){ alert('⏳ Лимит сўрови занжирда ёки сизда ҳуқуқ йўқ — ҳозир қатор қўшилмайди.'); return; }
    var bolim0 = e.target.closest('tr.lim-addrow').dataset.bolim;
    var blk = null;
    yangiBloklar.forEach(function(b){ if (b.ichida === bolim0) blk = b; });
    if (!blk){ blk = { ichida: bolim0, bolim:'', masul:'', rows:[] }; yangiBloklar.push(blk); }
    // tur — shu blokning oxirgi qatoridan meros
    var oxk = 'material';
    if (blk.rows.length) oxk = blk.rows[blk.rows.length-1].kind || 'material';
    else { var t0 = e.target.closest('tr.lim-addrow').previousElementSibling;
           while (t0 && !t0.classList.contains('block')){ if (t0.classList.contains('ish')){ oxk = (limRows[t0.dataset.id]||{}).kind || t0.dataset.kind || 'material'; break; } t0 = t0.previousElementSibling; } }
    blk.rows.push({name:'', unit:'', kind:oxk, vol:0, price:0});
    chizYangiBloklar(); hisobla();
    var qs = document.querySelectorAll('#ljBody tr.lim-addrow[data-bolim="'+CSS.escape(bolim0)+'"]');
    var prev = qs.length ? qs[0].previousElementSibling : null;
    if (prev && prev.querySelector('.yb-n')) prev.querySelector('.yb-n').focus();
  });

  // -------- ✂ БЎЛИШ --------
  var modalKey = null;
  function ochModal(key){
    modalKey = key;
    var tr = document.querySelector('#ljBody tr.ish[data-key="'+CSS.escape(key)+'"]');
    var iq = tr.querySelector('.in-q'), ip = tr.querySelector('.in-p');
    var q = iq?pf(iq.value):0, p = ip?pf(ip.value):0;
    document.getElementById('mInfo').innerHTML = '<b>'+esc(tr.dataset.name)+'</b> — ҳафталик режа: <b>'+fmt(q)+' '+esc(tr.dataset.unit)+'</b>, жорий нарх: <b>'+fmt(p)+'</b> сўм.<br>Эски нархда сўраладиган қисмни ёзинг — қолгани янги нархда алоҳида қатор бўлади.';
    document.getElementById('mEski').value=''; document.getElementById('mEski').max=q;
    document.getElementById('mYangi').value=''; document.getElementById('mIzoh').value='';
    document.getElementById('mPreview').textContent='—';
    document.getElementById('ljModalBg').classList.add('show');
  }
  function mPreview(){
    var tr = document.querySelector('#ljBody tr.ish[data-key="'+CSS.escape(modalKey)+'"]');
    var iq = tr.querySelector('.in-q'), ip = tr.querySelector('.in-p');
    var q = iq?pf(iq.value):0, p = ip?pf(ip.value):0;
    var eski = pf(document.getElementById('mEski').value), yangi = pf(document.getElementById('mYangi').value);
    if (eski<0 || eski>q || !yangi){ document.getElementById('mPreview').textContent='—'; return; }
    var qoldi = Math.round((q-eski)*1000)/1000;
    document.getElementById('mPreview').innerHTML =
      'Натижа:<br>&bull; '+fmt(eski)+' '+esc(tr.dataset.unit)+' × '+fmt(p)+' = <b>'+fmt(eski*p)+'</b> сўм (эски нарх)<br>'+
      '&bull; '+fmt(qoldi)+' '+esc(tr.dataset.unit)+' × '+fmt(yangi)+' = <b>'+fmt(qoldi*yangi)+'</b> сўм (янги нарх)<br>'+
      'Жами: <b>'+fmt(eski*p+qoldi*yangi)+'</b> сўм';
  }
  if (CAN_EDIT){
    document.getElementById('mEski').addEventListener('input', mPreview);
    document.getElementById('mYangi').addEventListener('input', mPreview);
    document.getElementById('mBekor').onclick = function(){ document.getElementById('ljModalBg').classList.remove('show'); };
    document.getElementById('mBol').onclick = function(){
      var tr = document.querySelector('#ljBody tr.ish[data-key="'+CSS.escape(modalKey)+'"]');
      var iq = tr.querySelector('.in-q');
      var q = iq?pf(iq.value):0;
      var eski = pf(document.getElementById('mEski').value), yangi = pf(document.getElementById('mYangi').value);
      if (eski<0 || eski>q){ alert('Эски объём 0 дан '+fmt(q)+' гача бўлиши керак'); return; }
      if (!yangi){ alert('Янги нархни киритинг'); return; }
      var qoldi = Math.round((q-eski)*1000)/1000;
      iq.value = eski;
      (bolaklar[modalKey] = bolaklar[modalKey]||[]).push({ qty:qoldi, price:yangi,
        izoh:document.getElementById('mIzoh').value||'янги нарх (бўлинган)' });
      document.getElementById('ljModalBg').classList.remove('show');
      redrawKey(modalKey);
    };
  }

  // -------- САҚЛАШ / ҲАФТАНИ ЁПИШ --------
  var limMode = 'qoralama';   // 'qoralama' (Сақлаш) | 'yubor' (▶ Лимитни юбориш/қўллаш) | 'zanjir'
  // Ҳафталик устунидаги қаторлар (сақлаш/юбориш ва «💾 Қоралама сақлаш» учун умумий)
  function haftaItems(){
    var items = [];
    ishRows().forEach(function(tr){
      if (rowDel(tr)) return;   // ўчирилган қаторнинг ҳафталиги ҳам кетмайди
      if (tr.dataset.dubl) return;   // бир хил номли 2-қатор — ҳафталиги биринчи қаторда
      var iq = tr.querySelector('.in-q'), ip = tr.querySelector('.in-p'), ii = tr.querySelector('.in-i');
      if (!iq) return;
      var q = pf(iq.value);
      if (q>0) items.push({ name:tr.dataset.name, bolim:tr.dataset.bolim, unit:tr.dataset.unit,
                            kind:tr.dataset.kind, qty:q, price:pf(ip.value), izoh: ii?ii.value:'' });
      (bolaklar[tr.dataset.key]||[]).forEach(function(b){
        if ((b.qty||0)>0) items.push({ name:tr.dataset.name, bolim:tr.dataset.bolim, unit:tr.dataset.unit,
                                       kind:tr.dataset.kind, qty:b.qty, price:b.price, izoh:b.izoh||'' });
      });
    });
    extralar.forEach(function(x){
      if ((x.qty||0)>0 && (x.name||'').trim())
        items.push({ name:x.name, bolim:x.bolim, unit:x.unit, kind:x.kind||'material',
                     qty:x.qty, price:x.price, izoh:x.izoh||'' });
    });
    // Аванслар (блок / қатор) — kind:'avans', miqdor 1, narx = summa
    Object.keys(avanslar).forEach(function(b){
      (avanslar[b]||[]).forEach(function(a){
        if ((a.sum||0) > 0) items.push({ name:avNom(b, a.qator), bolim:b, unit:'сўм', kind:'avans',
                                          qty:1, price:a.sum, izoh:a.izoh||'', avans_id:a.qator||null });
      });
    });
    // Yangi blok qatorlarining HAFTALIK ustuni ham haftalik so'rovga kiradi
    yangiBloklar.forEach(function(blk){
      blk.rows.forEach(function(x){
        if ((x.wq||0)>0 && (x.name||'').trim())
          items.push({ name:x.name, bolim:blkBolim(blk).trim(), unit:x.unit||'',
                       kind:x.kind||'material', qty:x.wq,
                       price:(x.wp||0) || (x.price||0),
                       izoh:(x.wi||'').trim() || x.izoh || '' });
      });
    });
    return items;
  }
  function yuborish(action, qaytar){
    yangiNomlarNoyob();
    hisobla();
    if (window._ljErr){ alert('⛔ Хато бор — аввал тўғриланг (юқоридаги рўйхат)'); return; }
    var items = haftaItems();
    // Умумий таҳрирлари: ўзгарган/ўчирилган мавжуд қаторлар + янги қаторлар
    var lp0 = limPayload();
    var limEdits = lp0.edits, limNew = lp0.yangi, limDel = lp0.del;
    var lsQ = document.getElementById('limStart'), leQ = document.getElementById('limEnd');
    var sanaOzgardi = !!(lsQ && leQ && (lsQ.value !== LIM_SANA0[0] || leQ.value !== LIM_SANA0[1]));
    var limBor = !!(limEdits.length || limNew.length || limDel.length);
    if (!items.length && !limBor && !sanaOzgardi){
      limZanjir=false; limMode='qoralama';
      var hD = haftaTop(sel);
      // Бўш ҚОРАЛАМА сақланади (2026-10-24): қаторлари ўчирилади; юбориш/янги ҳафта учун объём шарт
      if (action !== 'save' || !(hD && hD.status === 'draft')){
        if (!(paketYub && TAKLIF_EDIT)){ alert('Камида битта қаторга объём киритинг.'); return; }
      } else if (!confirm('Ҳафталикда объём йўқ — қоралама БЎШ сақланади (барча қаторлари ўчирилади). Давом этамизми?')) return;
    }
    if (limMode !== 'qoralama' && (!ADM_TOGRI || limZanjir) && limBor &&
        !confirm('Умумий лимит ўзгаришлари'+(items.length && PAKET_REJIM ? ' ва ҳафталик (БИРГА)' : '')+' СНАБЖЕНИЕ → ПТО → ДИРЕКТОР → ПРОВЕРЧИК → АДМИН занжирига сўров бўлиб кетади ва Тасдиқлар бўлимида кўринади. Давом этамизми?')){ limZanjir=false; limMode='qoralama'; return; }
    if (limMode === 'qoralama' && limBor &&
        !confirm((QORALAMA_BOR && !TAKLIF_EDIT ? 'ДИҚҚАТ: бу объектда сақланган ҚОРАЛАМА бор — у ҳозирги жадвал ҳолати билан АЛМАШТИРИЛАДИ.\n\n' : '')+
                 'Умумий лимит ўзгаришлари ҚОРАЛАМА сифатида сақланади (занжирга юборилмайди) — кейин «📝 Қораламани очиш» орқали давом этасиз. Юбориш учун «▶ Лимитни юбориш»ни босасиз. Давом этамизми?')){ return; }
    if (!items.length && action==='submit' && !paketYub){ alert('Ҳафтани ёпиш учун ҳафталик устунига объём киритинг.'); return; }
    var h = haftaTop(sel);
    var wsEl = document.getElementById('wkStart'), weEl = document.getElementById('wkEnd');
    var lsEl = document.getElementById('limStart'), leEl = document.getElementById('limEnd');
    var payload = { action:action, items:items, limit_edits:limEdits, limit_new:limNew, limit_del:limDel,
      hafta_id: (h && h.ruxsat && h.status !== 'draft') ? h.id : null,
      lim_zanjir: limZanjir, lim_qoralama: limMode === 'qoralama',
      week_start: (wsEl ? wsEl.value : '') || (h?h.ws:''),
      week_end: (weEl ? weEl.value : '') || (h?h.we:'') };
    if (lsEl && leEl){ payload.lim_start = lsEl.value || ''; payload.lim_end = leEl.value || ''; }
    if (TAKLIF_EDIT){
      // Taklif/qoralama tahririda: taklif qatorlari ham shu POST bilan saqlanadi
      var tq = taklifQatorlar();
      if (!tq.length){ alert('Камида битта таклиф қатори бўлиши керак.'); return; }
      payload.req_items = tq; payload.token = TAKLIF_TOKEN; taklifDirty = false;
    }
    limZanjir = false; limMode = 'qoralama';
    if (paketYub){
      // PAKET: tasdiq oynasi tugma bosilganda so'raldi; admin tanlagan bosqich ham ketadi
      payload.bosqich = paketYub === true ? '' : paketYub;
      paketYub = false;
    } else if (action==='submit' && WK_QOSH){
      if (!qaytar && !confirm('Умумий лимит занжирда турибди ('+WK_QOSH+' босқичи). Ҳафта унга ҚЎШИЛАДИ ва кейинги босқичлардан БИРГА ўтади. Давом этамизми?')) return;
    } else if (action==='submit' && !confirm('Ҳафта ёпилади — сўров тасдиқлаш занжирига (снабжения → ПТО хулосаси → директор → проверчик → админ) юборилади. Давом этамизми?')) return;
    // Forma ketgach kechikkan avtosaqlash eski holatni QAYTA yozib qo'ymasin
    yuborilmoqda = true; clearTimeout(autoT);
    payload.wk_token = WK_TOKEN;
    if (qaytar){ try { localStorage.setItem('rad_' + AUTO_PREF, JSON.stringify(snapshotOl())); } catch(e){} return payload; }
    // Boshqa PTO shu orada saqlagan bo'lsa server rad etadi — kiritilganlar shu nusxadan tiklanadi
    try { localStorage.setItem('rad_' + AUTO_PREF, JSON.stringify(snapshotOl())); } catch(e){}
    try { localStorage.removeItem(autoKey()); } catch(e){}
    document.getElementById('ljPayload').value = JSON.stringify(payload);
    document.getElementById('ljForm').submit();
  }
  // -------- 💾 ТАКЛИФНИ САҚЛАШ (занжирдаги сўров қаторлари) --------
  function taklifQatorlar(){
    var rows = [];
    yangiBloklar.forEach(function(blk){
      blk.rows.forEach(function(x){
        if ((x.name||'').trim())
          rows.push({ bolim:(blk.bolim||'').trim(), masul:(blk.masul||'').trim(), name:x.name,
                      unit:x.unit||'', kind:x.kind||'material', vol:x.vol||0, price:x.price||0,
                      note:x.izoh||'', asl:x.asl||null, tid:x.tid||null, bq:x.bq||0, bs:x.bs||0, tf:x.tf||[], oizoh:x.oizoh||'' });
      });
    });
    return rows;
  }
  function taklifSaqla(){
    yangiNomlarNoyob();
    hisobla();
    if (window._ljErr){ alert('⛔ Хато бор — аввал тўғриланг (юқоридаги рўйхат)'); return; }
    var rows = [];
    yangiBloklar.forEach(function(blk){
      blk.rows.forEach(function(x){
        if ((x.name||'').trim())
          rows.push({ bolim:(blk.bolim||'').trim(), masul:(blk.masul||'').trim(), name:x.name,
                      unit:x.unit||'', kind:x.kind||'material', vol:x.vol||0, price:x.price||0,
                      note:x.izoh||'', asl:x.asl||null, tid:x.tid||null, bq:x.bq||0, bs:x.bs||0, tf:x.tf||[], oizoh:x.oizoh||'' });
      });
    });
    if (!rows.length){ alert('Камида битта қатор бўлиши керак. Сўровни бутунлай бекор қилиш учун уни орқага қайтаринг ёки рад этинг.'); return; }
    var pay = { action:'req_save', token:TAKLIF_TOKEN, req_items:rows };
    // Ҳафталик устунига киритилганлар ҳам шу билан сақланади (2026-12-01: «Сақлаш (қоралама)»да ўчиб кетарди).
    // Сервер: action 'save' + req_items — аввал таклиф/қоралама, кейин ҳафталик (қоралама) сақланади
    if (haftaQosh(pay)){ pay.action = 'save'; pay.limit_edits = []; pay.limit_new = []; pay.limit_del = []; }
    yuborilmoqda = true; taklifDirty = false; clearTimeout(autoT);
    document.getElementById('ljPayload').value = JSON.stringify(pay);
    document.getElementById('ljForm').submit();
  }
  // Очиқ ҳафтанинг устунидаги қийматларни payload'га қўшади (ёпиқ/кўриш ҳафтаси — йўқ). true — қўшилди
  function haftaQosh(pay){
    var hI = tahrirmi() ? haftaItems() : [];
    if (!hI.length) return false;
    var h = haftaTop(sel), wsEl = document.getElementById('wkStart'), weEl = document.getElementById('wkEnd');
    pay.items = hI; pay.wk_token = WK_TOKEN;
    pay.hafta_id = (h && h.ruxsat && h.status !== 'draft') ? h.id : null;
    pay.week_start = (wsEl ? wsEl.value : '') || (h ? h.ws : '');
    pay.week_end = (weEl ? weEl.value : '') || (h ? h.we : '');
    try { localStorage.setItem('rad_' + AUTO_PREF, JSON.stringify(snapshotOl())); } catch(e){}
    return true;
  }
  var bRS = document.getElementById('btnReqSaqla');
  if (bRS) bRS.onclick = taklifSaqla;
  // -------- 💾 ҚОРАЛАМА САҚЛАШ (Умумий тўлиқ рўйхати серверга, занжирсиз) --------
  var bQ = document.getElementById('btnQoralama');
  if (bQ) bQ.onclick = function(){
    yangiNomlarNoyob();
    hisobla();
    if (window._ljErr){ alert('⛔ Хато бор — аввал тўғриланг (юқоридаги рўйхат)'); return; }
    var rows = [];
    ishRows().forEach(function(tr){
      if (rowDel(tr) || !tr.dataset.id) return;
      var x = limRow(tr), b = limBlok(tr.dataset.bolim);
      if (!(x.name||'').trim()) return;
      rows.push({ asl:+tr.dataset.id, name:x.name, unit:x.unit||'', kind:x.kind||'material', note:x.izoh||'',
                  bolim:(b.bolim||'').trim(), masul:(b.masul||'').trim(), vol:x.vol||0, price:x.price||0, bq:x.bq||0, bs:x.bs||0, tf:tfQ(tr, x) });
    });
    yangiBloklar.forEach(function(blk){
      blk.rows.forEach(function(x){
        if ((x.name||'').trim())
          rows.push({ asl:null, name:x.name, unit:x.unit||'', kind:x.kind||'material', note:x.izoh||'',
                      bolim:blkBolim(blk).trim(), masul:blkMasul(blk).trim(), vol:x.vol||0, price:x.price||0, bq:x.bq||0, bs:x.bs||0, tf:x.tf||[] });
      });
    });
    if (!rows.length){ alert('Қоралама учун камида битта қатор (иш номи) киритинг.'); return; }
    if (!confirm('Жадвал ҚОРАЛАМА сифатида сақланади (занжирга юборилмайди). Кейин шу жойидан давом этасиз. Давом этамизми?')) return;
    // Ҳафталик устунига киритилганлар ҳам шу билан САҚЛАНАДИ (аввал браузердан ўчиб кетарди, 2026-12-01)
    var pay = { action:'draft_save', req_items:rows };
    haftaQosh(pay);
    yuborilmoqda = true; clearTimeout(autoT);
    try { localStorage.removeItem(autoKey()); } catch(e){}
    document.getElementById('ljPayload').value = JSON.stringify(pay);
    document.getElementById('ljForm').submit();
  };
  // ▶ ЗАНЖИРГА ЮБОРИШ (qoralama, 2026-12-10): jadvaldagi taklif + haftalik ustun SAQLANIB, ikkalasi BIRGA
  // zanjirga ketadi (server: action=submit + req_items -> paket). Taklif tahrir rejimi bo'lmasa — oddiy forma.
  var pF = document.getElementById('paketForm');
  // Admin bosqich tanlasa — tugmadagi «→ ...» yozuvi tanlangan bosqichni ko'rsatadi (adashtirmasin)
  var pSel = pF && pF.querySelector('select[name="bosqich"]'), pBtn = pF && pF.querySelector('button[type="submit"]');
  if (pSel && pBtn){
    var pTo = pBtn.querySelector('.to'), pTo0 = pTo ? pTo.textContent : '';
    pSel.addEventListener('change', function(){
      if (!pTo){ pTo = document.createElement('span'); pTo.className = 'to'; pBtn.appendChild(pTo); }
      pTo.textContent = pSel.value ? '→ ' + pSel.options[pSel.selectedIndex].text : pTo0;
      pTo.style.display = pTo.textContent ? '' : 'none';
    });
  }
  if (pF && TAKLIF_EDIT) pF.addEventListener('submit', function(e){
    e.preventDefault(); e.stopImmediatePropagation();
    if (!confirm(PAKET_REJIM ? 'Умумий лимит ва ҳафталик БИРГА занжирга (снабжения → ПТО хулосаси → директор → проверчик → админ) юборилсинми?'
                             : 'Умумий лимит занжирга (снабжения → ПТО хулосаси → директор → проверчик → админ) юборилсинми? Ҳафталик қоралама бўлиб сақланади ва алоҳида юборилади.')) return;
    var sel_ = pF.querySelector('select[name="bosqich"]');
    paketYub = (sel_ && sel_.value) ? sel_.value : true;
    yuborish('submit');
    paketYub = false;
  }, true);
  // BITTA YUBORISH (2026-12-11): limit zanjirda, haftalikka miqdor yozilgan — chapdagi «Директорга юбориш»
  // (oldinga) avval taklif + haftalikni saqlab limit zanjiriga QO'SHADI, keyin limitni o'tkazadi (ikkalasi birga)
  if (WK_QOSH && CAN_EDIT) document.querySelectorAll('form.lim-amal-f').forEach(function(f){
    if (!f.querySelector('input[data-oldinga]')) return;
    f.addEventListener('submit', function(e){
      if (e.defaultPrevented || !(tahrirmi() && haftaItems().length)) return;
      e.preventDefault(); e.stopImmediatePropagation();
      var pay = yuborish('submit', true);
      if (!pay){ yuborilmoqda = false; return; }
      var lf = document.getElementById('ljForm'), fd = new FormData(lf);
      fd.set('payload', JSON.stringify(pay));
      f.querySelectorAll('button').forEach(function(b){ b.disabled = true; });
      fetch(lf.action || location.href, { method:'POST', body:fd, credentials:'same-origin' })
        .then(function(r){ return r.text(); })
        .then(function(t){
          // Haftalik zanjirga ulanmadi (xato) — xabarni ko'rsatish uchun sahifa yangilanadi, limit o'tkazilmaydi
          if (t.indexOf('"paket": true') < 0){ location.reload(); return; }
          f.submit();
        })
        .catch(function(){ yuborilmoqda = false; f.querySelectorAll('button').forEach(function(b){ b.disabled = false; });
                           alert('Ҳафталик сақланмади — интернетни текшириб қайта уриниб кўринг.'); });
    }, true);
  });
  // BOSQICH EGASI: «✓ Нархланди» / «▶ Директорга» va h.k. bosilganda haftalikdagi o'zgarishlar AVVAL saqlanadi,
  // keyin hafta keyingi bosqichga o'tadi (2026-12-17: snab «Сақлаш»ni unutsa o'zgarish yo'qolmasin)
  var WK_OLDINGA = ['snab_return', 'pto_send_dir', 'dir_approve', 'prov_approve', 'approve'];
  document.addEventListener('submit', function(e){
    var f = e.target;
    if (!f || !f.querySelector || e.defaultPrevented || yuborilmoqda || (f.classList && f.classList.contains('lim-amal-f'))) return;
    var a = f.querySelector('input[name="action"]');
    if (!a || WK_OLDINGA.indexOf(a.value) < 0) return;
    var h = haftaTop(sel);
    if (!(h && h.ruxsat && h.status !== 'draft' && tahrirmi() && haftaItems().length)) return;
    if ((f.getAttribute('action') || '').indexOf('/' + h.id + '/') < 0) return;   // boshqa hafta formasi
    e.preventDefault(); e.stopImmediatePropagation();
    var pay = yuborish('save', true);
    if (!pay){ yuborilmoqda = false; return; }
    var lf = document.getElementById('ljForm'), fd = new FormData(lf);
    fd.set('payload', JSON.stringify(pay));
    f.querySelectorAll('button').forEach(function(b){ b.disabled = true; });
    fetch(lf.action || location.href, { method:'POST', body:fd, credentials:'same-origin' })
      .then(function(r){ return r.text().then(function(t){ return { r:r, t:t }; }); })
      .then(function(x){
        var m = x.t.match(/<div class="msg error">([^<]*)<\/div>/);
        if (!x.r.ok || m || (x.r.url || '').indexOf('ziddiyat') >= 0){
          alert('Ҳафталик сақланмади — ҳафта кейинги босқичга ЎТКАЗИЛМАДИ.' + (m ? ' ' + m[1] : ''));
          location.reload(); return;
        }
        try { localStorage.removeItem('rad_' + AUTO_PREF); } catch(e2){}
        f.submit();
      })
      .catch(function(){ yuborilmoqda = false; f.querySelectorAll('button').forEach(function(b){ b.disabled = false; });
                         alert('Ҳафталик сақланмади — интернетни текшириб қайта уриниб кўринг.'); });
  }, true);
  if (TAKLIF_EDIT){
    // Saqlanmagan tahrir bilan bosqichni o'tkazib yubormaslik
    document.querySelectorAll('form.lim-amal-f').forEach(function(f){
      f.addEventListener('submit', function(e){
        if (taklifDirty){ e.preventDefault(); e.stopImmediatePropagation();
          alert('Таклифда САҚЛАНМАГАН ўзгариш бор — аввал «💾 Таклифни сақлаш»ни босинг.'); }
      }, true);
    });
    window.addEventListener('beforeunload', function(e){
      if (taklifDirty && !yuborilmoqda){ e.preventDefault(); e.returnValue = ''; }
    });
  }
  var bS = document.getElementById('btnSaqla'), bY = document.getElementById('btnYopish');
  if (bS) bS.onclick = function(){ yuborish('save'); };
  if (bY) bY.onclick = function(){ yuborish('submit'); };
  // ▶ Лимитни юбориш — Умумий ўзгаришларини кейинги фойдаланувчига (занжирга) жўнатиш
  var limZanjir = false;   // admin «Занжирга юбориш»ни танласа true bo'ladi
  var LIM_SANA0 = [ (document.getElementById('limStart')||{}).value || '', (document.getElementById('limEnd')||{}).value || '' ];
  // Умумий ўзгаришлари: {edits:[{id,...}], del:[id], yangi:[...]} — фақат ҲАҚИҚИЙ ўзгарганлар
  function limPayload(){
    var out = { edits:[], del:[], yangi:[] };
    if (!LIM_EDIT && !LIM_QOSH) return out;
    if (LIM_EDIT) ishRows().forEach(function(tr){
      var id = tr.dataset.id; if (!id) return;
      var x = limRows[id]; if (!x) return;
      if (x.del){ out.del.push(+id); return; }
      var b = limBlok(tr.dataset.bolim);
      var e = { id:+id, name:(x.name||'').trim(), unit:(x.unit||'').trim(), kind:x.kind||'material', note:(x.izoh||'').trim(),
                bolim:(b.bolim||'').trim(), masul:(b.masul||'').trim(), vol:x.vol||0, price:x.price||0,
                bq:x.bq||0, bs:x.bs||0, tf:tfQ(tr, x) };
      var asl = { name:tr.dataset.name, unit:tr.dataset.unit, kind:tr.dataset.kind||'material', note:tr.dataset.izoh||'',
                  bolim:tr.dataset.bolim, masul:(document.querySelector('#ljBody tr.block[data-bolim="'+CSS.escape(tr.dataset.bolim)+'"]')||{dataset:{}}).dataset.masul||'' };
      var ozg = Math.abs(e.vol-pf(tr.dataset.vol))>0.0001 || Math.abs(e.price-pf(tr.dataset.price))>0.0001 ||
                Math.abs(e.bq-pf(tr.dataset.bq))>0.0001 || Math.abs(e.bs-pf(tr.dataset.bs))>0.001;
      Object.keys(asl).forEach(function(k){ if (e[k] !== asl[k]) ozg = true; });
      if (JSON.stringify(e.tf) !== JSON.stringify(tfOqi(tr))) ozg = true;     // qator ichi (batafsil) o'zgardi
      if (ozg) out.edits.push(e);
    });
    yangiBloklar.forEach(function(blk){
      blk.rows.forEach(function(x){
        if ((x.name||'').trim())
          out.yangi.push({ bolim:blkBolim(blk), masul:blkMasul(blk), name:x.name, unit:x.unit||'',
                           kind:x.kind||'material', vol:x.vol||0, price:x.price||0, note:x.izoh||'', asl:x.asl||null,
                           bq:x.bq||0, bs:x.bs||0, tf:x.tf||[] });
      });
    });
    return out;
  }
  function limOzgarishBor(){
    var lsE = document.getElementById('limStart'), leE = document.getElementById('limEnd');
    if (lsE && leE && (lsE.value !== LIM_SANA0[0] || leE.value !== LIM_SANA0[1])) return true;
    var lp = limPayload();
    return !!(lp.edits.length || lp.del.length || lp.yangi.length);
  }
  var bLimZ = document.getElementById('btnLimZanjir');
  if (bLimZ) bLimZ.onclick = function(){
    if (!limOzgarishBor()){
      alert('Умумий устунда ўзгариш йўқ.\nАввал Умумий объём/нархни ўзгартиринг ёки «+ Блок (бўлим)» билан янги блок киритинг — кейин занжирга юборасиз.');
      return;
    }
    limZanjir = true; limMode = 'zanjir';
    yuborish('save');
  };
  var bLim = document.getElementById('btnLimYubor');
  if (bLim) bLim.onclick = function(){
    var lp = limPayload();
    if (!(lp.edits.length || lp.del.length || lp.yangi.length)){
      alert('Умумий устунда ўзгариш йўқ.\nАввал Умумий объём/нархни ўзгартиринг ёки «+ Блок (бўлим)» билан янги блок киритинг — кейин шу тугма билан юборасиз.');
      return;
    }
    limMode = 'yubor';
    yuborish('save');
  };

  // -------- 📊 НАРХ ТАРИХИ --------
  document.getElementById('btnExcel').onclick = function(){
    // Tanlangan hafta bilan birga yuklab olish ('yangi' — hali saqlanmagan, haftasiz)
    var hid = '';
    if (sel !== 'yangi') hid = sel.slice(1);
    else if (DRAFT_ID !== null) hid = DRAFT_ID;
    if (!hid){
      // Янги (сақланмаган) ҳафта: ёзилган рақамлар фақат шу браузерда — Excel эса сервердан олинади
      var kiritilgan = ishRows().some(function(tr){ return rowWeek(tr).q > 0; }) ||
                       extralar.some(function(x){ return (x.qty||0) > 0; });
      if (kiritilgan){
        alert('Бу ҳафта ҳали сақланмаган — Excel файлга чиқмайди.\nАввал «Сақлаш»ни босинг, кейин «Эксел»ни юкланг.');
        return;
      }
      location.href = EXPORT_URL + '&haftasiz=1';     // ҳафта йўқ — фақат тўлиқ лимит варағи
      return;
    }
    location.href = EXPORT_URL + '&hafta=' + hid;
  };

  // -------- 🖨 ЧОП ЭТИШ: танланган ҳафтада СЎРАЛГАН қаторлар, тури ва ҳафталик изоҳи билан --------
  // (2026-11-12, фойдаланувчи талаби.) «Фақат сўралганлар» белгиси олинса — тўлиқ жадвал чиқади.
  // Чоп ҳам Excel каби (2026-11-18, фойдаланувчи): Times New Roman 14, ҳамма катакда чегара,
  // тури тўлиқ сўз билан (Материал / Иш ҳақи / Машина части / Кўзда тутилмаган), Амал устуни йўқ,
  // жадвал A4 альбом кенглигига сиғадиган қилиб кичрайтирилади (Excelдаги «1 бет кенглигига» каби).
  var KIND_TOLIQ = {material:'Материал', labor:'Иш ҳақи', machinery:'Машина части', other:'Кўзда тутилмаган', avans:'Аванс'};
  function chopTozala(){
    document.body.classList.remove('chop-faol');
    var t = document.getElementById('ljTbl'); if (t) t.style.zoom = '';
    document.querySelectorAll('.kbadge[data-asl]').forEach(function(b){ b.textContent = b.dataset.asl; delete b.dataset.asl; });
    document.body.classList.remove('chop-hafta');
    document.querySelectorAll('.chop-yoq').forEach(function(x){ x.classList.remove('chop-yoq'); });
    document.querySelectorAll('.chop-yashir').forEach(function(x){ x.classList.remove('chop-yashir'); });
    document.querySelectorAll('.chop-wi, .chop-val').forEach(function(x){ x.remove(); });
  }
  function chopTayyorla(){
    chopTozala();
    chopQatorlar();
    document.querySelectorAll('#ljTbl .kbadge').forEach(function(b){
      var tr = b.closest('tr'), k = tr && tr.dataset.kind;
      if (k && KIND_TOLIQ[k] && b.textContent !== KIND_TOLIQ[k]){ b.dataset.asl = b.textContent; b.textContent = KIND_TOLIQ[k]; }
    });
    document.body.classList.add('chop-faol');
    var t = document.getElementById('ljTbl');
    if (t){
      // Кенгликни ЧОП қоидалари билан ўлчаймиз: @media print қоидалари вақтинча «all» қилинади
      var almash = [];
      Array.prototype.forEach.call(document.styleSheets, function(ss){
        var qq; try { qq = ss.cssRules; } catch(e){ return; }
        Array.prototype.forEach.call(qq || [], function(r){
          if (r.media && r.media.mediaText === 'print'){ r.media.mediaText = 'all'; almash.push(r); }
        });
      });
      var W = t.getBoundingClientRect().width, P = 1060;   // A4 альбом − 7 мм четлар ≈ 1069px
      almash.forEach(function(r){ r.media.mediaText = 'print'; });
      if (W > P) t.style.zoom = (P / W).toFixed(3);
    }
  }
  function chopQatorlar(){
    var h = haftaTop(sel), edit = tahrirmi();
    var cb = document.getElementById('chopFaqat');
    var faqat = !cb || cb.checked;
    var bloklar = {}, soni = 0;
    var rows = ishRows();
    var bor = rows.map(function(tr){
      var q = rowWeek(tr).q > 0;
      if (q){ soni++; bloklar[tr.dataset.bolim||''] = true; }
      return q;
    });
    document.querySelectorAll('#ljBody tr.avans').forEach(function(tr){ bloklar[tr.dataset.bolim||''] = true; });
    // Матнли катаклар: input/textarea ўрнига тўлиқ матн (чопда кесилиб қолмасин)
    document.querySelectorAll('#ljTbl input.wkin.tx, #ljTbl textarea.wkin.tx').forEach(function(el){
      if (el.classList.contains('in-i') || el.classList.contains('yb-wi')) { el.classList.add('chop-yashir'); return; }
      if (el.offsetParent === null && !el.classList.contains('iz-pop')) return;   // яширин майдон (изоҳ — чопда кўринади)
      var sp = document.createElement('span'); sp.className = 'chop-val'; sp.textContent = el.value || '';
      el.parentNode.insertBefore(sp, el.nextSibling); el.classList.add('chop-yashir');
    });
    // Ҳафталик изоҳ — экранда ✎ орқасида; чопда «Изоҳ» устунида кўринади
    rows.forEach(function(tr, i){
      if (!bor[i]) return;
      var matn = '';
      if (edit){ var ta = tr.querySelector('.in-i'); matn = ta ? (ta.value||'').trim() : ''; }
      else { var its = (h && h.items[tr.dataset.key]) || []; matn = its.length ? (its[0].izoh||'').trim() : ''; }
      var iz = tr.querySelector('.c-izoh');
      if (!matn || !iz || iz.querySelector('.iz-hafta')) return;   // ҳафталик изоҳ аллақачон устунда
      var ta2 = iz.querySelector('textarea');
      var mavjud = (ta2 ? ta2.value : iz.textContent).trim();
      if (mavjud === matn) return;                   // ёпиқ ҳафтада изоҳ устунида шундоқ ҳам турибди
      var d = document.createElement('div'); d.className = 'chop-wi'; d.textContent = 'Ҳафталик изоҳ: ' + matn;
      iz.appendChild(d);
    });
    var nomEl = document.getElementById('chopHafta'), th = document.getElementById('wkHead');
    if (nomEl) nomEl.textContent = (th ? th.textContent.replace('✏️', '').replace('🔒', '').trim() : '') +
      ((faqat && soni) ? ' — ҳафталик сўров (фақат сўралган қаторлар)' : '');
    if (!faqat || !soni) return;                     // ҳафтада ҳеч нарса сўралмаган — тўлиқ жадвал
    document.body.classList.add('chop-hafta');
    rows.forEach(function(tr, i){ if (!bor[i]) tr.classList.add('chop-yoq'); });
    document.querySelectorAll('#ljBody tr.block, #ljBody tr.subtotal').forEach(function(tr){
      if (!bloklar[tr.dataset.bolim||'']) tr.classList.add('chop-yoq');
    });
    otaGuruhlar().forEach(function(g){
      if (g.bloklar.every(function(b){ return b.classList.contains('chop-yoq'); })){
        g.p.classList.add('chop-yoq'); if (g.s) g.s.classList.add('chop-yoq');
      }
    });
  }
  window.addEventListener('beforeprint', chopTayyorla);
  window.addEventListener('afterprint', chopTozala);
  (function(){
    var cb = document.getElementById('chopFaqat'), btn = document.getElementById('btnChop');
    try { if (cb && localStorage.getItem('lj_chop_faqat') === '0') cb.checked = false; } catch(e){}
    if (cb) cb.onchange = function(){ try { localStorage.setItem('lj_chop_faqat', cb.checked ? '1' : '0'); } catch(e){} };
    if (btn) btn.onclick = function(){ window.print(); };
  })();
  document.getElementById('btnHisobot').onclick = function(){
    var rows = [];
    HAFTA.forEach(function(h){
      var hamma = [];
      Object.keys(h.items).forEach(function(k){ h.items[k].forEach(function(x,i){ hamma.push([x, i>0]); }); });
      (h.boshqa||[]).forEach(function(x){ hamma.push([x, false]); });
      hamma.forEach(function(pair){
        var x = pair[0];
        if (x.qty>0) rows.push({ ish:x.name+(x.bolim?(' ('+x.bolim+')'):''), hafta:h.raqam, locked:h.locked,
                                 unit:x.unit, vol:x.qty, narx:x.price,
                                 summa:x.sum!==undefined?x.sum:(x.qty*x.price),
                                 izoh: pair[1] ? (x.izoh||'бўлинган — янги нарх') : (x.izoh||'') });
      });
    });
    rows.sort(function(a,b){ return a.ish.localeCompare(b.ish) || a.hafta-b.hafta; });
    var html = '<thead><tr><th class="g-main">Иш тури</th><th class="g-main">Ҳафта</th><th class="g-main">Объём</th><th class="g-main">Ўша пайт нархи</th><th class="g-main">Сумма</th><th class="g-main">Изоҳ</th></tr></thead><tbody>';
    var joriy = null, s = { vol:0, summa:0, unit:'' };
    function jamiSatr(){ return '<tr class="subtotal"><td colspan="2" style="text-align:right;">Жами:</td><td class="num">'+fmt(s.vol)+' '+esc(s.unit)+'</td><td class="num">ўртача '+(s.vol?fmt(s.summa/s.vol):0)+'</td><td class="num">'+fmt(s.summa)+'</td><td></td></tr>'; }
    rows.forEach(function(r){
      if (joriy!==null && joriy!==r.ish){ html += jamiSatr(); s = { vol:0, summa:0, unit:'' }; }
      joriy = r.ish; s.vol+=r.vol; s.summa+=r.summa; s.unit=r.unit;
      html += '<tr'+(r.izoh?' class="split"':'')+'><td>'+esc(r.ish)+'</td><td class="ctr">'+r.hafta+'-ҳафта '+(r.locked?'🔒':'✏️')+'</td><td class="num">'+fmt(r.vol)+' '+esc(r.unit)+'</td><td class="num">'+fmt(r.narx)+'</td><td class="num">'+fmt(r.summa)+'</td><td style="font-size:11.5px;">'+esc(r.izoh||'')+'</td></tr>';
    });
    if (joriy!==null) html += jamiSatr();
    if (!rows.length) html += '<tr><td colspan="6" style="text-align:center; color:#1f2937; padding:20px;">Ҳали ҳафталик сўровлар йўқ.</td></tr>';
    html += '</tbody>';
    document.getElementById('hisobotTbl').innerHTML = html;
    document.getElementById('jadvalWrap').style.display='none';
    document.getElementById('hisobotWrap').style.display='';
  };
  document.getElementById('btnHisobotYop').onclick = function(){
    document.getElementById('hisobotWrap').style.display='none';
    document.getElementById('jadvalWrap').style.display='';
  };

  // -------- 💾 АВТОСАҚЛАШ: свет ўчса ҳам ёзилганлар йўқолмайди --------
  var AUTO_PREF = 'ljauto_' + C.PK + '_l' + C.LIM_RAQAM + '_';
  function autoKey(){ return AUTO_PREF + sel; }
  function snapshotOl(){
    var rows = {}, lim = {};
    ishRows().forEach(function(tr){
      var iq=tr.querySelector('.in-q'), ip=tr.querySelector('.in-p'), ii=tr.querySelector('.in-i');
      if (iq && ((iq.value||'')!=='' || (ii&&ii.value) ||
                 (ip && (ip.value||'')!=='' && Math.abs(pf(ip.value)-pf(tr.dataset.price))>0.0001)))
        rows[tr.dataset.key] = { q:iq.value, p:ip?ip.value:'', i:ii?ii.value:'' };
    });
    if (LIM_EDIT){
      // faqat o'zgargan mavjud qatorlar va bloklar
      var lp = limPayload();
      lp.edits.forEach(function(e){ lim[e.id] = limRows[e.id]; });
      lp.del.forEach(function(id){ lim[id] = limRows[id]; });
    }
    return { t:Date.now(),
      ws:(document.getElementById('wkStart')||{}).value||'',
      we:(document.getElementById('wkEnd')||{}).value||'',
      rows:rows, lim:lim, limBloklar:(LIM_EDIT ? limBloklar : {}), token:(TAKLIF_EDIT ? TAKLIF_TOKEN : ''),
      wk:WK_TOKEN, lt:LIM_TOKEN,
      bolaklar:bolaklar, extralar:extralar, yangiBloklar:yangiBloklar, avanslar:avanslar };
  }
  var autoT = null;
  function autoSaqla(){
    if (!tahrirmi() || yuborilmoqda) return;
    clearTimeout(autoT);
    autoT = setTimeout(function(){
      try {
        if (yuborilmoqda) return;
        var s = snapshotOl();
        var bolakBor = Object.keys(bolaklar).some(function(k){ return (bolaklar[k]||[]).length; });
        var avBor = Object.keys(avanslar).some(function(k){ return (avanslar[k]||[]).length; });
        var bosh = !Object.keys(s.rows).length && !Object.keys(s.lim).length &&
                   !bolakBor && !extralar.length && !yangiBloklar.length && !avBor;
        if (bosh) localStorage.removeItem(autoKey());
        else localStorage.setItem(autoKey(), JSON.stringify(s));
      } catch(e){}
    }, 600);
  }
  // Avto yangilash (base_site): saqlanmagan tahrir bo'lsa sahifa O'ZI yangilanmaydi, faqat yozuv chiqadi
  window.qerpOzgarishBor = function(){
    if (taklifDirty || yuborilmoqda) return true;
    try { if (localStorage.getItem(autoKey())) return true; } catch(e){}
    return false;
  };
  function autoTikla(){
    if (!tahrirmi()) return;
    var s = null;
    try { s = JSON.parse(localStorage.getItem(autoKey())||'null'); } catch(e){}
    if (!s || !s.rows) return;
    // 2026-12-02: BOSHQA XODIM shu orada saqlagan bo'lsa — brauzerdagi eski (saqlanmagan) tahrir serverdagi
    // yangi holat ustiga qo'yilmaydi: hamma bir xil ma'lumotni ko'radi. (Eski yozuvlarda belgi yo'q — tegilmaydi.)
    var eskirdi = false;
    if (s.wk !== undefined && s.wk !== WK_TOKEN){
      eskirdi = eskirdi || Object.keys(s.rows).length > 0 || (s.extralar||[]).length > 0;
      s.rows = {}; s.extralar = []; s.bolaklar = {}; s.avanslar = {};
    }
    if (s.lt !== undefined && s.lt !== LIM_TOKEN){
      eskirdi = eskirdi || Object.keys(s.lim||{}).length > 0 || (LIM_EDIT && (s.yangiBloklar||[]).length > 0);
      s.lim = {}; s.limBloklar = {}; if (LIM_EDIT) s.yangiBloklar = [];
    }
    if (TAKLIF_EDIT && s.token !== TAKLIF_TOKEN && (s.yangiBloklar||[]).length) eskirdi = true;
    if (eskirdi){
      try { localStorage.removeItem(autoKey()); } catch(e){}
      var ogoh = document.createElement('div');
      ogoh.className = 'lj-eskirdi';
      ogoh.setAttribute('role', 'status');
      ogoh.style.cssText = 'margin:8px 0; padding:9px 14px; border-radius:10px; background:#FFFBEB; border:1px solid #F3D9A4; color:#92400E; font-size:13px; font-weight:600;';
      ogoh.textContent = 'Сиз сақламаган ўзгаришлар бор эди, лекин бу орада бошқа ходим маълумотни ўзгартирди — сервердаги охирги ҳолат кўрсатилди.';
      var tbl = document.getElementById('ljBody'); var joy = tbl && tbl.closest('table');
      if (joy && joy.parentNode) joy.parentNode.insertBefore(ogoh, joy);
      if (!Object.keys(s.rows).length && !Object.keys(s.lim||{}).length) return;
    }
    var sAvBor = Object.keys(s.avanslar||{}).some(function(k){ return (s.avanslar[k]||[]).length; });
    if (!LIM_EDIT && !Object.keys(s.rows).length && !(s.extralar||[]).length && !sAvBor &&
        !(TAKLIF_EDIT && s.token === TAKLIF_TOKEN && (s.yangiBloklar||[]).length) &&
        !Object.keys(s.bolaklar||{}).some(function(k){ return (s.bolaklar[k]||[]).length; })){
      // faqat Умумий (blok) tahriri saqlangan edi, u esa endi yopiq — tiklanadigan narsa yo'q
      try { localStorage.removeItem(autoKey()); } catch(e){}
      return;
    }
    // Умумий tahriri yopiq bo'lsa (zanjir/qulf) — eski saqlanmagan bloklar tiklanmaydi
    if (LIM_EDIT){
      Object.keys(s.lim||{}).forEach(function(id){ if (s.lim[id] && typeof s.lim[id] === 'object' && 'name' in s.lim[id]) limRows[id] = s.lim[id]; });
      Object.keys(s.limBloklar||{}).forEach(function(k){ limBloklar[k] = s.limBloklar[k]; });
    }
    // MUHIM: renderAll o'zi extralar/bolaklarni joriy haftadan qayta o'rnatadi,
    // shuning uchun snapshot AVVAL render, KEYIN ustiga qo'yiladi
    renderAll(); requestAnimationFrame(nomKengayHammasi);
    extralar = s.extralar || [];
    if (s.avanslar) avanslar = s.avanslar;
    chizAvanslar();
    if (LIM_EDIT) yangiBloklar = s.yangiBloklar || [];
    else if (TAKLIF_EDIT){ if (s.token === TAKLIF_TOKEN && (s.yangiBloklar||[]).length) yangiBloklar = s.yangiBloklar; }
    else yangiBloklar = [];
    Object.keys(s.bolaklar||{}).forEach(function(k){
      if ((s.bolaklar[k]||[]).length) bolaklar[k] = s.bolaklar[k];
    });
    chizExtralar();
    chizYangiBloklar();
    Object.keys(s.bolaklar||{}).forEach(function(k){
      if ((s.bolaklar[k]||[]).length) redrawKey(k);
    });
    var wsI=document.getElementById('wkStart'), weI=document.getElementById('wkEnd');
    if (wsI && s.ws) wsI.value=s.ws;
    if (weI && s.we) weI.value=s.we;
    Object.keys(s.rows).forEach(function(k){
      var tr=document.querySelector('#ljBody tr.ish[data-key="'+CSS.escape(k)+'"]'); if(!tr) return;
      var v=s.rows[k], iq=tr.querySelector('.in-q'), ip=tr.querySelector('.in-p'), ii=tr.querySelector('.in-i');
      if (iq && v.q!=='') iq.value=v.q;
      if (ip && v.p!=='') ip.value=v.p;
      if (ii && v.i){ ii.value=v.i; izohKengay(ii); wiBelgi(tr.querySelector('.in-i-tgl'), ii); }
    });
    hisobla();
    var el = document.getElementById('ljAuto');
    if (el){
      el.style.display='flex';
      el.querySelector('.t').textContent = new Date(s.t).toLocaleString('ru-RU');
      // Qaysi tugma: Умумий (blok/qator) tiklangan bo'lsa — qoralama/limit, haftalik bo'lsa — Сақлаш
      var limTik = LIM_EDIT && (yangiBloklar.length || Object.keys(s.lim||{}).length);
      var wkTik = Object.keys(s.rows||{}).length || extralar.length;
      var q = el.querySelector('.qaysi');
      if (q){
        var m = [];
        if (limTik) m.push('Умумий лимит учун — «💾 Қоралама сақлаш» (кейин давом этасиз) ёки «▶ Лимитни ' + (ADM_TOGRI ? 'қўллаш' : 'юбориш') + '»');
        if (wkTik) m.push('ҳафталик учун — яшил «💾 Сақлаш»');
        q.textContent = m.length ? ('Ишончли сақлаш учун: ' + m.join('; ') + '.') : 'Ишончли сақлаш учун «Сақлаш»ни босинг.';
      }
    }
  }
  // 🔍 БАЖАРИЛГАН ТАФСИЛОТИ (2026-12-14, фойдаланувчи: «бажарилганга ўтган қаторлар объёмлари устига мишкани олиб
  // бориб икки марта босса қайси ҳафтада олингани кўриниши керак»): Бажарилган катагида dblclick — ҳафталар рўйхати
  function bajTafsil(td){
    var tr = td.closest('tr'); if (!tr) return;
    var nom, bolim, kind, unit, bq, bs;
    if (tr.classList.contains('ish')){
      nom = tr.dataset.name; bolim = tr.dataset.bolim; kind = tr.dataset.kind || 'material'; unit = tr.dataset.unit || '';
      bq = pf(tr.dataset.bq); bs = pf(tr.dataset.bs);
    } else if (tr._ybx){
      var x = tr._ybx, blk = yangiBloklar[+tr.dataset.bi] || {};
      nom = x.name; bolim = blkBolim(blk); kind = x.kind || 'material'; unit = x.unit || ''; bq = x.bq || 0; bs = x.bs || 0;
    } else return;
    var k = tr.dataset.key || wkKey(nom, bolim, kind), qat = [], tq = 0, ts = 0, jq = 0, js = 0;
    var HOLAT = {approved:'✓ Тасдиқланган', draft:'Қоралама', snab:'⏳ Снабжения', pto2:'⏳ ПТО хулосаси', dir:'⏳ Директор',
                 prov:'⏳ Проверчик', submitted:'⏳ Админ'};
    HAFTA.forEach(function(h){
      var arr = (h.items || {})[k] || (h.boshqa || []).filter(function(b){ return wkKey(b.name, b.bolim, b.kind) === k; });
      if (!arr || !arr.length) return;
      var q = 0, sm = 0; arr.forEach(function(a){ q += a.qty || 0; sm += a.sum || 0; });
      if (Math.abs(q) < 0.0005 && Math.abs(sm) < 0.005) return;
      if (h.status === 'approved'){ tq += q; ts += sm; } else if (h.status !== 'draft'){ jq += q; js += sm; }
      qat.push('<tr' + (h.status === 'approved' ? '' : ' class="jar"') + '><td>' + h.raqam + '-ҳафта <span class="dt">' + esc(h.sana) + '</span></td><td>' +
               esc(HOLAT[h.status] || h.status) + '</td><td class="n">' + fmt(q) + ' ' + esc(unit) + '</td><td class="n">' + fmt(sm) + '</td></tr>');
    });
    if (bq > 0.0005 || bs > 0.005)
      qat.unshift('<tr><td>Лимитгача (қўлда)</td><td>—</td><td class="n">' + fmt(bq) + ' ' + esc(unit) + '</td><td class="n">' + fmt(bs) + '</td></tr>');
    var pop = document.getElementById('bajPop');
    if (!pop){ pop = document.createElement('div'); pop.id = 'bajPop'; pop.className = 'baj-pop'; document.body.appendChild(pop); }
    pop.innerHTML = '<div class="hd"><b>' + esc(nom) + '</b><button type="button" class="x" aria-label="Ёпиш">×</button></div>' +
      (bolim ? '<div class="bl">' + esc(bolim) + '</div>' : '') +
      (qat.length
        ? '<table><thead><tr><th>Ҳафта</th><th>Ҳолати</th><th class="n">Объём</th><th class="n">Сумма</th></tr></thead><tbody>' + qat.join('') + '</tbody></table>' +
          '<div class="ft">Бажарилган (тасдиқланган): <b>' + fmt(tq + bq) + ' ' + esc(unit) + ' · ' + fmt(ts + bs) + '</b>' +
          (Math.abs(jq) > 0.0005 || Math.abs(js) > 0.005 ? '<br>⏳ Жараёнда: ' + fmt(jq) + ' ' + esc(unit) + ' · ' + fmt(js) : '') + '</div>'
        : '<div class="bo">Бу қатор ҳали бирорта ҳафтада олинмаган.</div>');
    pop.querySelector('.x').onclick = function(){ pop.style.display = 'none'; };
    pop.style.display = 'block';
    var r = td.getBoundingClientRect(), w = pop.offsetWidth, hh = pop.offsetHeight;
    var left = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
    var top = r.bottom + 6; if (top + hh > window.innerHeight - 8) top = Math.max(8, r.top - hh - 6);
    pop.style.left = left + 'px'; pop.style.top = top + 'px';
  }
  (function(){
    var wrp = document.getElementById('jadvalWrap'); if (!wrp) return;
    wrp.addEventListener('dblclick', function(e){
      var td = e.target.closest('td'); if (!td) return;
      if (!(td.classList.contains('c-fqty') || td.classList.contains('c-fsum') || td.querySelector('.yb-bq, .yb-bs'))) return;
      bajTafsil(td);
    });
    document.addEventListener('mousedown', function(e){
      var pop = document.getElementById('bajPop');
      if (pop && pop.style.display === 'block' && !pop.contains(e.target)) pop.style.display = 'none';
    });
    document.addEventListener('keydown', function(e){
      var pop = document.getElementById('bajPop'); if (e.key === 'Escape' && pop) pop.style.display = 'none';
    });
  })();
  var acBtn = document.getElementById('ljAutoClear');
  if (acBtn) acBtn.onclick = function(){
    if (!confirm('Тикланган (сақланмаган) ўзгаришлар ўчирилади. Давом этамизми?')) return;
    // Kechikkan avtosaqlash (600 ms) qayta yozib qo'ymasin; shu limitning BARCHA tab kalitlari o'chadi
    yuborilmoqda = true; clearTimeout(autoT);
    try {
      Object.keys(localStorage).forEach(function(k){ if (k.indexOf(AUTO_PREF) === 0) localStorage.removeItem(k); });
    } catch(e){}
    // Ishonchli: yangi sahifa ?tozala=1 bilan ochiladi va kalitlarni YANA o'chiradi (poyga bo'lmasin)
    try { var u0 = new URL(location.href); u0.searchParams.set('tozala', '1'); location.href = u0.toString(); }
    catch(e){ location.reload(); }
  };
  ['wkStart','wkEnd'].forEach(function(id){
    var el = document.getElementById(id);
    if (el){ el.addEventListener('change', autoSaqla); el.addEventListener('input', wkHeadYangila); el.addEventListener('change', wkHeadYangila); }
  });
  // Hafta BOSHI yozilsa — TUGASHI avtomatik (+6 kun, 7 kunlik hafta)
  (function(){
    var ws0 = document.getElementById('wkStart'), we0 = document.getElementById('wkEnd');
    if (!ws0 || !we0) return;
    ws0.addEventListener('change', function(){
      if (!ws0.value) return;
      var d = new Date(ws0.value + 'T00:00:00');
      if (isNaN(d.getTime())) return;
      d.setDate(d.getDate() + 6);
      var m = String(d.getMonth()+1).padStart(2,'0'), dd = String(d.getDate()).padStart(2,'0');
      we0.value = d.getFullYear() + '-' + m + '-' + dd;
      wkHeadYangila();
      autoSaqla();
    });
    // Umumiy limit davri: boshlanish yozilsa tugash bo'sh bo'lsa hech narsa majburlanmaydi (davr erkin)
  })();
  // Eski (14 kundan o'tgan) avtosaqlashlarni tozalash
  try {
    for (var ai = localStorage.length - 1; ai >= 0; ai--){
      var kk = localStorage.key(ai);
      if (kk && kk.indexOf('ljauto_') === 0){
        var vv = JSON.parse(localStorage.getItem(kk)||'null');
        if (!vv || !vv.t || (Date.now()-vv.t) > 14*24*3600*1000) localStorage.removeItem(kk);
      }
    }
  } catch(e){}

  window.addEventListener('pageshow', function(e){ if (e.persisted) yuborilmoqda = false; });

  // ?tozala=1 — «Керак эмас, ўчириш» dan keyin: avtosaqlash kalitlari tiklanishdan OLDIN o'chiriladi
  (function(){
    try {
      var u1 = new URL(location.href);
      if (u1.searchParams.get('tozala') === '1'){
        Object.keys(localStorage).forEach(function(k){ if (k.indexOf(AUTO_PREF) === 0) localStorage.removeItem(k); });
        u1.searchParams.delete('tozala');
        history.replaceState(null, '', u1.toString());
      }
    } catch(e){}
  })();
  renderAll(); requestAnimationFrame(nomKengayHammasi); setTimeout(nomKengayHammasi, 300);
  // Ikki PTO ziddiyati: server saqlamadi (?ziddiyat=1) — yuborilgan nusxa qaytadan qo'yiladi
  try {
    var _u = new URL(location.href);
    if (_u.searchParams.get('ziddiyat') === '1'){
      var _rad = localStorage.getItem('rad_' + AUTO_PREF);
      if (_rad) localStorage.setItem(autoKey(), _rad);
      _u.searchParams.delete('ziddiyat'); history.replaceState(null, '', _u.toString());
    }
    localStorage.removeItem('rad_' + AUTO_PREF);
  } catch(e){}
  autoTikla();

  // -------- Blok / blokcha / asosiy blok yig'ish: «−» qatorlarini yashiradi, «+» ochadi (2026-12-08) --------
  // Holat shu foydalanuvchining brauzerida saqlanadi (saqlash/qayta yuklashda o'zgarmaydi); so'rov keyingi
  // bosqichga yuborilsa YIG_BOSQICH o'zgaradi — hamma bloklar ochiq ko'rinadi. Blok jami qatori doim ko'rinadi.
  (function(){
    if (!YIG_KALIT) return;
    var yopiq = {};
    try {
      var d = JSON.parse(localStorage.getItem(YIG_KALIT) || 'null');
      if (d && d.b === YIG_BOSQICH) (d.y || []).forEach(function(k){ yopiq[k] = 1; });
      else localStorage.removeItem(YIG_KALIT);
    } catch(e){}
    function yoz(){
      try {
        var y = Object.keys(yopiq);
        if (y.length) localStorage.setItem(YIG_KALIT, JSON.stringify({ b: YIG_BOSQICH, y: y }));
        else localStorage.removeItem(YIG_KALIT);
      } catch(e){}
    }
    function kalit(tr){
      if (tr.classList.contains('pblock')) return 'p:' + (tr.dataset.ota || '');
      var b = tr.dataset.bolim;
      if (b === undefined && tr.dataset.bi !== undefined){ var yb = yangiBloklar[+tr.dataset.bi]; b = yb ? (yb.ichida !== undefined ? yb.ichida : yb.bolim) : ''; }
      return 'b:' + bkKey(b || '');
    }
    function tugma(tr, yop){
      var td = tr.cells[0]; if (!td) return;
      var bt = td.querySelector('.yig-btn');
      if (!bt){
        bt = document.createElement('button'); bt.type = 'button'; bt.className = 'yig-btn';
        td.textContent = ''; td.appendChild(bt);
      }
      bt.textContent = yop ? '+' : '−';
      bt.title = yop ? 'Очиш — блок қаторларини кўрсатиш' : 'Ёпиш — блок қаторларини яшириш';
      bt.setAttribute('aria-expanded', yop ? 'false' : 'true');
    }
    function qoll(){
      var qi = document.getElementById('ljQidir'), izla = !!(qi && qi.value.trim());   // izlashda — hammasi ochiq
      ['ljBody', 'yangiBody'].forEach(function(id){
        var tb = document.getElementById(id); if (!tb) return;
        var pY = false, inP = false, aY = false, bY = false, bch = false;
        Array.prototype.forEach.call(tb.rows, function(tr){
          var c = tr.classList, h;
          if (c.contains('pblock')){
            pY = !izla && !!yopiq[kalit(tr)]; inP = true; aY = bY = false; bch = false;
            tugma(tr, pY); c.remove('yig-ich'); return;
          }
          if (c.contains('psubtotal')){ inP = pY = aY = bY = false; c.remove('yig-ich'); return; }
          if (c.contains('exhdr')){ aY = bY = false; bch = false; c.toggle('yig-ich', pY); return; }
          if (c.contains('block')){
            var y = !izla && !!yopiq[kalit(tr)];
            bch = c.contains('blokcha');
            if (bch) h = pY || aY;
            else { h = pY; aY = inP ? false : y; }   // asosiy blok sarlavhasi yo'q joyda (yangi bloklar) — blokchalari ham
            bY = y; tugma(tr, y); c.toggle('yig-ich', h); return;
          }
          if (c.contains('subtotal')){ c.toggle('yig-ich', pY || (bch && aY)); bY = false; return; }
          c.toggle('yig-ich', pY || bY || (bch && aY));
        });
      });
    }
    var kadr = null;
    function navbat(){ if (kadr) return; kadr = requestAnimationFrame(function(){ kadr = null; qoll(); }); }
    document.addEventListener('click', function(e){
      var bt = e.target.closest && e.target.closest('.yig-btn'); if (!bt) return;
      var tr = bt.closest('tr'), k = kalit(tr);
      if (yopiq[k]) delete yopiq[k]; else yopiq[k] = 1;
      yoz(); qoll();
    });
    ['ljBody', 'yangiBody'].forEach(function(id){
      var tb = document.getElementById(id); if (tb) new MutationObserver(navbat).observe(tb, { childList: true });
    });
    var qi = document.getElementById('ljQidir'); if (qi) qi.addEventListener('input', navbat);
    window.ljYigQoll = qoll;
    qoll();
  })();

  // Saqlash / qulfcha / ruxsat / boshqa xodim o'zgarishi — sahifa qayta yuklanadi: joy base_site.html dagi
  // umumiy «qerpJoy» bilan KO'RINIB TURGAN QATOR bo'yicha tiklanadi (2026-12-08)
})();
