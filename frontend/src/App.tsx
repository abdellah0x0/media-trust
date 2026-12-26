import { ChangeEvent, DragEvent, FormEvent, ReactNode, useEffect, useState } from 'react'
import { Activity, ArrowLeft, FileImage, Fingerprint, History, ImagePlus, Library, LockKeyhole, LogOut, Menu, Search, ShieldCheck, Upload, Users } from 'lucide-react'

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000/api'
type User = { id: string; email: string; role: string }
type Page = 'dashboard' | 'register' | 'verify' | 'contents' | 'detail' | 'history' | 'report' | 'admin'
type Content = { id: string; title: string; declared_author?: string; description?: string; license?: string; created_at: string; sha256: string; fingerprints?: { phash: string; dhash: string } }
type Report = {
  verdict: 'AUTHENTIC' | 'TRANSFORMED_COPY' | 'UNKNOWN'; explanation: string; similarity_score: number
  author?: string | null; registered_at?: string | null; sha256: { submitted: string; match: boolean; matched_version?: string | null; registered_original?: string | null }
  watermark: { recognized: boolean; watermark_id?: string | null; confidence?: number }
  signature_valid?: boolean | null; registry_integrity?: boolean | null; matched_content?: { id: string; title: string; declared_author?: string | null; sha256: string }
  original_image_accessible?: boolean; submitted_image_retained?: boolean; comparison?: { ssim?: number | null; alignment?: string | null; heatmap_available?: boolean }
  alerts: string[]; candidates?: Array<{ content: { id: string; title: string; declared_author?: string }; similarity_score: number; ssim?: number | null }>
  verification_id?: string; report_url?: string; difference_map_base64?: string | null
}
type HistoryEntry = { id: string; verdict: Report['verdict']; created_at: string; result: Report }

export default function App() {
  const [token, setToken] = useState(localStorage.getItem('token') || '')
  const [user, setUser] = useState<User | null>(null)
  const [authMode, setAuthMode] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState(''); const [password, setPassword] = useState('')
  const [page, setPage] = useState<Page>('dashboard'); const [items, setItems] = useState<Content[]>([])
  const [selected, setSelected] = useState<Content | null>(null); const [report, setReport] = useState<Report | null>(null)
  const [history, setHistory] = useState<HistoryEntry[]>([]); const [stats, setStats] = useState({ contents: 0, verifications: 0 })
  const [file, setFile] = useState<File | null>(null); const [preview, setPreview] = useState('')
  const [error, setError] = useState(''); const [notice, setNotice] = useState(''); const [busy, setBusy] = useState(false); const [dragging, setDragging] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const headers = { Authorization: `Bearer ${token}` }

  useEffect(() => {
    if (!token) return
    fetch(`${API}/auth/me`, { headers }).then(r => r.ok ? r.json() : Promise.reject()).then(setUser).catch(() => { localStorage.removeItem('token'); setToken(''); setUser(null) })
  }, [token])
  useEffect(() => {
    if (!user) return
    fetch(`${API}/contents`, { headers }).then(r => r.ok ? r.json() : Promise.reject()).then(setItems).catch(() => setError('Impossible de charger vos contenus.'))
    fetch(`${API}/dashboard/stats`, { headers }).then(r => r.ok ? r.json() : Promise.reject()).then(setStats).catch(() => undefined)
  }, [user, token])
  useEffect(() => {
    if (page === 'history' && token) fetch(`${API}/verifications`, { headers }).then(r => r.ok ? r.json() : Promise.reject()).then(setHistory).catch(() => setError('Impossible de charger l’historique.'))
  }, [page, token])
  useEffect(() => {
    if (!file) { setPreview(''); return }
    const url = URL.createObjectURL(file); setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [file])

  async function authSubmit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setError('')
    try {
      if (authMode === 'register') {
        const registration = await fetch(`${API}/auth/register`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email, password }) })
        if (!registration.ok) throw new Error((await registration.json()).detail || 'Inscription impossible')
      }
      const body = new URLSearchParams({ username: email, password })
      const response = await fetch(`${API}/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body })
      if (!response.ok) throw new Error((await response.json()).detail || 'Connexion impossible')
      const data = await response.json(); localStorage.setItem('token', data.access_token); setToken(data.access_token)
    } catch (e) { setError(e instanceof Error ? e.message : 'Erreur réseau') } finally { setBusy(false) }
  }
  function logout() { localStorage.removeItem('token'); setToken(''); setUser(null); setPage('dashboard'); setReport(null) }
  function chooseFile(next?: File) {
    setError(''); setNotice('')
    if (!next) return
    const ext = next.name.split('.').pop()?.toLowerCase()
    if (!['jpg', 'jpeg', 'png'].includes(ext || '')) { setFile(null); setError('Choisissez un fichier JPG, JPEG ou PNG.'); return }
    setFile(next)
  }
  function onDrop(e: DragEvent<HTMLDivElement>) { e.preventDefault(); setDragging(false); chooseFile(e.dataTransfer.files[0]) }

  async function registerImage(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!file) return
    const formElement = e.currentTarget; const form = new FormData(formElement); form.set('file', file)
    setBusy(true); setError(''); setNotice('')
    try {
      const response = await fetch(`${API}/contents/register`, { method: 'POST', headers, body: form }); const data = await response.json()
      if (!response.ok) throw new Error(data.detail || 'Enregistrement impossible')
      setNotice(`Image enregistrée. Identifiant de tatouage : ${data.watermark_id}`); setFile(null); formElement.reset(); await reloadContents(); setPage('contents')
    } catch (e) { setError(e instanceof Error ? e.message : 'Erreur réseau') } finally { setBusy(false) }
  }
  async function reloadContents() {
    const response = await fetch(`${API}/contents`, { headers }); if (response.ok) setItems(await response.json())
    const dashboard = await fetch(`${API}/dashboard/stats`, { headers }); if (dashboard.ok) setStats(await dashboard.json())
  }
  async function verifyImage(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!file) return
    setBusy(true); setError(''); setNotice('')
    try {
      const body = new FormData(); body.set('file', file)
      const response = await fetch(`${API}/verify`, { method: 'POST', headers, body }); const data = await response.json()
      if (!response.ok) throw new Error(data.detail || 'La vérification a échoué')
      setReport(data); setPage('report'); setStats(s => ({ ...s, verifications: s.verifications + 1 }))
    } catch (e) { setError(e instanceof Error ? e.message : 'Erreur réseau') } finally { setBusy(false) }
  }
  async function openHistory(id: string) {
    setBusy(true); setError('')
    try {
      const response = await fetch(`${API}/verifications/${id}`, { headers }); if (!response.ok) throw new Error('Rapport introuvable')
      const data = await response.json(); setReport({ ...data.result, verification_id: data.id, report_url: `/api/verifications/${data.id}/report` }); setFile(null); setPage('report')
    } catch (e) { setError(e instanceof Error ? e.message : 'Erreur réseau') } finally { setBusy(false) }
  }
  function openContent(item: Content) { setSelected(item); setPage('detail') }

  const pageTitles: Record<Page, string> = { dashboard: 'Vue d’ensemble', register: 'Enregistrer une image', verify: 'Vérifier une image', contents: 'Mes contenus', detail: 'Détail du contenu', history: 'Historique', report: 'Rapport de vérification', admin: 'Administration' }
  const nav = [
    { id: 'dashboard' as Page, label: 'Vue d’ensemble', icon: ShieldCheck }, { id: 'register' as Page, label: 'Enregistrer une image', icon: ImagePlus },
    { id: 'verify' as Page, label: 'Vérifier une image', icon: Search }, { id: 'contents' as Page, label: 'Mes contenus', icon: Library },
    { id: 'history' as Page, label: 'Historique', icon: History },
  ]

  return <div className="shell">
    <aside className={`sidebar ${mobileOpen?'mobile-open':''}`}>
      <div className="brand"><span className="brand-icon"><Fingerprint size={22}/></span><span>Media<span className="aqua">Trust</span></span></div>
      <div className="nav-label">ESPACE DE TRAVAIL</div>
      {nav.map(item => { const Icon = item.icon; return <button key={item.id} className={`nav ${page === item.id || (item.id === 'contents' && page === 'detail') || (item.id === 'verify' && page === 'report') ? 'active' : ''}`} onClick={() => { setError(''); setPage(item.id); setMobileOpen(false) }}><Icon/>{item.label}</button> })}
      {user?.role === 'admin' && <button className={`nav ${page === 'admin' ? 'active' : ''}`} onClick={() => {setPage('admin');setMobileOpen(false)}}><Users/>Administration</button>}
      <div className="side-bottom"><div className="secure"><LockKeyhole size={16}/><span>Vos fichiers restent privés</span></div></div>
    </aside>
    <main>
      <header><button className="mobile-menu" aria-label="Menu" onClick={()=>setMobileOpen(v=>!v)}><Menu/></button><span className="crumb">Espace de travail <b>/</b> {pageTitles[page]}</span>{user&&<div className="user-pill"><span className="avatar">{user.email[0].toUpperCase()}</span>{user.email}<button onClick={logout} title="Se déconnecter"><LogOut size={16}/></button></div>}</header>

      {user && page === 'dashboard' && <section className="content">
        <div className="welcome"><div><div className="eyebrow">VOTRE ESPACE MEDIATRUST</div><h1>Bonjour, {user.email.split('@')[0]}</h1><p>Protégez vos images et vérifiez les correspondances avec les preuves disponibles.</p></div><button className="primary" onClick={() => setPage('register')}><ImagePlus size={18}/> Enregistrer une image</button></div>
        <div className="stats"><article><span className="stat-icon blue"><Library/></span><small>Images enregistrées</small><strong>{stats.contents}</strong><em>Votre collection</em></article><article><span className="stat-icon cyan"><Search/></span><small>Vérifications réalisées</small><strong>{stats.verifications}</strong><em>Historique de vos analyses</em></article><article><span className="stat-icon green"><ShieldCheck/></span><small>Registre</small><strong>Actif</strong><em>Preuves signées et chaînées</em></article></div>
        <div className="panel"><h2>Commencez</h2><p>Enregistrez un original ou vérifiez une image sans l’ajouter à votre collection.</p><div className="quick-actions"><button className="quick-action" onClick={() => setPage('register')}><ImagePlus/> Enregistrer un original</button><button className="quick-action" onClick={() => { setFile(null); setPage('verify') }}><Search/> Vérifier une image</button></div></div>
      </section>}

      {user && page === 'register' && <section className="content"><Back onClick={() => setPage('dashboard')}>Retour au tableau de bord</Back><div className="welcome"><div><div className="eyebrow">NOUVELLE PREUVE</div><h1>Enregistrer une image</h1><p>L’original, sa version tatouée, un manifeste signé et ses empreintes seront conservés.</p></div></div>{notice&&<div className="notice"><ShieldCheck/><div><strong>Enregistrement terminé</strong><span>{notice}</span></div></div>}{error&&<div className="error form-error">{error}</div>}
        <form className="register-grid" onSubmit={registerImage}><div className="panel form-panel"><h2>Informations de l’image</h2><label>Titre<input name="title" required maxLength={250} placeholder="Ex. Paysage au bord du lac"/></label><label>Auteur déclaré<input name="declared_author" maxLength={250} placeholder="Nom de l’auteur"/></label><label>Description<textarea name="description" maxLength={10000} rows={4} placeholder="Contexte ou détails utiles"/></label><div className="two-fields"><label>Licence<input name="license" maxLength={120} placeholder="Ex. CC BY 4.0"/></label><label>Date de création déclarée<input name="declared_creation_date" type="datetime-local"/></label></div></div><div className="panel form-panel"><h2>Fichier original</h2><Dropzone file={file} preview={preview} dragging={dragging} setDragging={setDragging} onDrop={onDrop} chooseFile={chooseFile}/>{file&&<FileRow file={file} remove={()=>setFile(null)}/>}<div className="privacy-hint"><LockKeyhole size={16}/> Original et version protégée conservés séparément dans votre espace.</div><button className="primary full" disabled={busy||!file}>{busy?'Enregistrement et protection…':'Enregistrer et protéger'}</button></div></form>
      </section>}

      {user && page === 'verify' && <section className="content"><Back onClick={() => setPage('dashboard')}>Retour au tableau de bord</Back><div className="welcome"><div><div className="eyebrow">ANALYSE SANS ENREGISTREMENT</div><h1>Vérifier une image</h1><p>L’image soumise sera traitée pour cette analyse et ne sera pas ajoutée à vos contenus.</p></div></div>{error&&<div className="error form-error">{error}</div>}
        <form className="verify-layout" onSubmit={verifyImage}><div className="panel form-panel"><h2>Image à vérifier</h2><Dropzone file={file} preview={preview} dragging={dragging} setDragging={setDragging} onDrop={onDrop} chooseFile={chooseFile}/>{file&&<FileRow file={file} remove={()=>setFile(null)}/>}<button className="primary full" disabled={busy||!file}>{busy?'Comparaison des preuves…':'Lancer la vérification'}</button></div><div className="panel verify-notes"><h2>Comment lire le résultat</h2><p><b>AUTHENTIC</b> : fichier identique et preuves disponibles valides.</p><p><b>TRANSFORMED_COPY</b> : copie transformée probable, appuyée par plusieurs signaux.</p><p><b>UNKNOWN</b> : aucune correspondance fiable. Ce verdict ne signifie jamais « falsifiée ».</p><p className="muted">Une ressemblance visuelle ne prouve pas à elle seule une copie. Les seuils de similarité sont provisoires.</p></div></form>
      </section>}

      {user && page === 'contents' && <section className="content"><div className="welcome"><div><div className="eyebrow">VOTRE COLLECTION</div><h1>Mes contenus</h1><p>{items.length} image{items.length===1?'':'s'} enregistrée{items.length===1?'':'s'}.</p></div><button className="primary" onClick={() => setPage('register')}><ImagePlus size={18}/> Enregistrer</button></div>{error&&<div className="error form-error">{error}</div>}<div className="panel">{items.length?<ContentList items={items} open={openContent}/>:<Empty>Vous n’avez pas encore enregistré d’image.<button className="text-button" onClick={()=>setPage('register')}>Enregistrer une image</button></Empty>}</div></section>}

      {user && page === 'detail' && selected && <section className="content"><Back onClick={() => setPage('contents')}>Retour à mes contenus</Back><div className="welcome"><div><div className="eyebrow">CONTENU ENREGISTRÉ</div><h1>{selected.title}</h1><p>Enregistrée le {new Date(selected.created_at).toLocaleString('fr-FR')}</p></div></div><div className="detail-grid"><div className="panel"><h2>Image originale</h2><AuthenticatedImage contentId={selected.id} token={token}/></div><div className="panel"><h2>Image protégée</h2><AuthenticatedImage contentId={selected.id} token={token} variant="protected"/></div><div className="panel detail-info"><h2>Informations et empreintes</h2><dl><dt>Auteur déclaré</dt><dd>{selected.declared_author||'Non renseigné'}</dd><dt>Licence</dt><dd>{selected.license||'Non renseignée'}</dd><dt>SHA-256</dt><dd className="hash">{selected.sha256}</dd><dt>pHash</dt><dd className="hash">{selected.fingerprints?.phash||'—'}</dd><dt>dHash</dt><dd className="hash">{selected.fingerprints?.dhash||'—'}</dd></dl></div></div><CertificateSummary contentId={selected.id} token={token}/></section>}

      {user && page === 'report' && report && <section className="content"><Back onClick={() => { setFile(null); setPage('verify') }}>Nouvelle vérification</Back><ReportView report={report} filePreview={preview} sourceFile={file} token={token} onHistory={()=>setPage('history')}/></section>}

      {user && page === 'history' && <section className="content"><div className="welcome"><div><div className="eyebrow">VOTRE ACTIVITÉ</div><h1>Historique des vérifications</h1><p>Les images soumises ne sont pas conservées. Les rapports et les cartes de différences restent disponibles.</p></div></div>{error&&<div className="error form-error">{error}</div>}<div className="panel">{history.length?<div className="content-list">{history.map(item=><button key={item.id} className="content-row" onClick={()=>openHistory(item.id)}><span className={`verdict-dot ${item.verdict.toLowerCase()}`}/><span className="row-main"><strong>{item.verdict}</strong><small>{new Date(item.created_at).toLocaleString('fr-FR')} · {item.result.matched_content?.title||'Aucun candidat'}</small></span><span className="row-hash">{Math.round((item.result.similarity_score||0)*100)} %</span></button>)}</div>:<Empty>Aucune vérification pour le moment.<button className="text-button" onClick={()=>setPage('verify')}>Vérifier une image</button></Empty>}</div></section>}

      {user && page === 'admin' && user.role === 'admin' && <AdminPage token={token}/ >}

      {!user && <section className="auth-wrap"><div className="auth-card"><div className="auth-symbol"><Fingerprint size={27}/></div><div className="eyebrow">LA CONFIANCE, À CHAQUE PIXEL</div><h1>{authMode==='login'?'Ravi de vous revoir':'Créer votre espace'}</h1><p className="auth-desc">{authMode==='login'?'Connectez-vous pour retrouver vos images et vos rapports.':'Protégez et vérifiez l’authenticité de vos images.'}</p><form onSubmit={authSubmit}><label>Adresse courriel<input type="email" value={email} onChange={e=>setEmail(e.target.value)} placeholder="vous@exemple.com" required/></label><label>Mot de passe<input type="password" value={password} onChange={e=>setPassword(e.target.value)} placeholder="12 caractères minimum" minLength={12} required/></label>{error&&<div className="error">{error}</div>}<button className="primary full" disabled={busy}>{busy?'Veuillez patienter…':authMode==='login'?'Se connecter':'Créer mon compte'}</button></form><div className="switch">{authMode==='login'?'Vous découvrez MediaTrust ?':'Vous avez déjà un compte ?'} <button onClick={()=>{setAuthMode(authMode==='login'?'register':'login');setError('')}}>{authMode==='login'?'Créer un compte':'Se connecter'}</button></div><div className="auth-foot"><LockKeyhole size={14}/> Connexion sécurisée par jeton JWT</div></div></section>}
    </main>
  </div>
}

function Back({children,onClick}:{children:string;onClick:()=>void}) { return <button className="back" onClick={onClick}><ArrowLeft size={16}/>{children}</button> }
function Empty({children}:{children:ReactNode}) { return <div className="empty"><Fingerprint size={35}/><span>{children}</span></div> }
function FileRow({file,remove}:{file:File;remove:()=>void}) { return <div className="file-row"><FileImage size={18}/><span>{file.name}</span><button type="button" onClick={remove}>Retirer</button></div> }
function Dropzone({file,preview,dragging,setDragging,onDrop,chooseFile}:{file:File|null;preview:string;dragging:boolean;setDragging:(v:boolean)=>void;onDrop:(e:DragEvent<HTMLDivElement>)=>void;chooseFile:(file?:File)=>void}) {
  return <div className={`dropzone ${dragging?'dragging':''}`} onDragOver={e=>{e.preventDefault();setDragging(true)}} onDragLeave={()=>setDragging(false)} onDrop={onDrop} onClick={()=>document.getElementById('image-file')?.click()} role="button" tabIndex={0} onKeyDown={e=>e.key==='Enter'&&document.getElementById('image-file')?.click()}><input id="image-file" type="file" accept="image/jpeg,image/png,.jpg,.jpeg,.png" hidden onChange={(e:ChangeEvent<HTMLInputElement>)=>chooseFile(e.target.files?.[0])}/>{file&&preview?<img className="preview" src={preview} alt="Aperçu de l’image"/>:<><span className="upload-icon"><Upload/></span><strong>Déposez votre image ici</strong><span>ou cliquez pour sélectionner un fichier</span><small>JPG, JPEG ou PNG · 15 Mo maximum</small></>}</div>
}
function ContentList({items,open}:{items:Content[];open:(item:Content)=>void}) { return <div className="content-list">{items.map(item=><button className="content-row" key={item.id} onClick={()=>open(item)}><span className="row-icon"><FileImage size={18}/></span><span className="row-main"><strong>{item.title}</strong><small>{item.declared_author||'Auteur non renseigné'} · {new Date(item.created_at).toLocaleDateString('fr-FR')}</small></span><span className="row-hash">SHA-256 {item.sha256.slice(0,12)}…</span></button>)}</div> }
function AuthenticatedImage({contentId,token,variant='original'}:{contentId:string;token:string;variant?:'original'|'protected'}) {
  const [url,setUrl]=useState(''); const [failed,setFailed]=useState(false)
  useEffect(()=>{let objectUrl='';let alive=true;fetch(`${API}/contents/${contentId}/${variant}`,{headers:{Authorization:`Bearer ${token}`}}).then(r=>{if(!r.ok)throw new Error();return r.blob()}).then(blob=>{objectUrl=URL.createObjectURL(blob);if(alive)setUrl(objectUrl)}).catch(()=>setFailed(true));return()=>{alive=false;if(objectUrl)URL.revokeObjectURL(objectUrl)}},[contentId,token,variant])
  return url?<img className="detail-image" src={url} alt={variant==='original'?'Image originale':'Image protégée'}/>:<div className="empty">{failed?'Image indisponible.':'Chargement de l’image…'}</div>
}
function CertificateSummary({contentId,token}:{contentId:string;token:string}) {
  const [data,setData]=useState<any>(null); const [failed,setFailed]=useState(false)
  useEffect(()=>{fetch(`${API}/contents/${contentId}/certificate`,{headers:{Authorization:`Bearer ${token}`}}).then(r=>r.ok?r.json():Promise.reject()).then(setData).catch(()=>setFailed(true))},[contentId,token])
  return <div className="panel certificate-summary"><h2>Certificat et preuves</h2>{failed?<span className="proof-badge invalid">Certificat indisponible</span>:data?<div className="proof-list"><span className={`proof-badge ${data.signature_valid?'valid':'invalid'}`}>Signature {data.signature_valid?'valide':'invalide'}</span><span className={`proof-badge ${data.registry_integrity?'valid':'invalid'}`}>Registre {data.registry_integrity?'intègre':'à vérifier'}</span><span className={`proof-badge ${data.watermark.matches_manifest?'valid':'invalid'}`}>Tatouage {data.watermark.matches_manifest?'reconnu':'non reconnu'}</span><code>{data.watermark.watermark_id||'Aucun identifiant extrait'}</code></div>:<span className="proof-loading">Vérification des preuves…</span>}</div>
}
function ReportView({report,filePreview,sourceFile,token,onHistory}:{report:Report;filePreview:string;sourceFile:File|null;token:string;onHistory:()=>void}) {
  const [source,setSource]=useState(''); const [pdfError,setPdfError]=useState('')
  useEffect(()=>{let objectUrl='';let alive=true;if(report.original_image_accessible&&report.matched_content?.id){fetch(`${API}/contents/${report.matched_content.id}/original`,{headers:{Authorization:`Bearer ${token}`}}).then(r=>r.ok?r.blob():Promise.reject()).then(blob=>{objectUrl=URL.createObjectURL(blob);if(alive)setSource(objectUrl)}).catch(()=>undefined)}return()=>{alive=false;if(objectUrl)URL.revokeObjectURL(objectUrl)}},[report.original_image_accessible,report.matched_content?.id,token])
  const verdictClass=report.verdict.toLowerCase()
  async function downloadPdf() {
    if(!report.verification_id)return
    setPdfError('')
    try {
      const url=sourceFile?`${API}/verifications/${report.verification_id}/report/export`:`${API}/verifications/${report.verification_id}/report`
      const form=new FormData();if(sourceFile)form.set('file',sourceFile)
      const response=await fetch(url,{method:sourceFile?'POST':'GET',headers:{Authorization:`Bearer ${token}`},...(sourceFile?{body:form}:{})})
      if(!response.ok)throw new Error('Impossible de créer le PDF')
      const objectUrl=URL.createObjectURL(await response.blob());const anchor=document.createElement('a');anchor.href=objectUrl;anchor.download=`mediatrust-${report.verification_id}.pdf`;anchor.click();setTimeout(()=>URL.revokeObjectURL(objectUrl),1000)
    } catch { setPdfError('L’export PDF a échoué. Réessayez.') }
  }
  const scorePercent=Math.max(0,Math.min(100,Math.round((report.similarity_score||0)*100)))
  return <><div className="report-heading"><div><div className="eyebrow">RAPPORT DE VÉRIFICATION</div><h1>Résultat de l’analyse</h1></div><span className={`verdict-badge ${verdictClass}`}>{report.verdict}</span></div><div className="notice"><ShieldCheck/><div><strong>{report.explanation}</strong><span>Une image inconnue n’est jamais automatiquement considérée comme falsifiée.</span></div></div><div className="stats report-stats"><article><small>Score de similarité</small><strong>{scorePercent} %</strong><em>Seuils provisoires, non calibrés</em></article><article><small>SHA-256</small><strong>{report.sha256.match?'Identique':'Différent'}</strong><em>{report.sha256.matched_version||'Aucune correspondance exacte'}</em></article><article><small>SSIM après alignement</small><strong>{report.comparison?.ssim==null?'—':`${Math.round(report.comparison.ssim*100)} %`}</strong><em>{report.comparison?.alignment||'Aucun candidat visuel'}</em></article></div><div className="panel proof-panel"><h2>Preuves vérifiées</h2><div className="proof-list"><span className={`proof-badge ${report.watermark.recognized?'valid':'neutral'}`}>Tatouage {report.watermark.recognized?'reconnu':'non reconnu'}</span><span className={`proof-badge ${report.signature_valid?'valid':'invalid'}`}>Signature {report.signature_valid==null?'indisponible':report.signature_valid?'valide':'invalide'}</span><span className={`proof-badge ${report.registry_integrity?'valid':'invalid'}`}>Registre {report.registry_integrity==null?'indisponible':report.registry_integrity?'intègre':'invalide'}</span></div>{report.matched_content&&<p className="candidate-line">Candidat : <strong>{report.matched_content.title}</strong> · Auteur déclaré : {report.author||'non renseigné'} · {report.registered_at?new Date(report.registered_at).toLocaleString('fr-FR'):'date inconnue'}</p>}</div><div className="compare-grid"><div className="panel"><h2>Image soumise — aperçu temporaire</h2>{filePreview?<img className="detail-image" src={filePreview} alt="Image soumise, conservée uniquement dans le navigateur"/>:<div className="empty">L’image soumise n’a pas été conservée et n’est plus disponible.</div>}</div><div className="panel"><h2>Original enregistré</h2>{source?<img className="detail-image" src={source} alt="Original enregistré"/>:<div className="empty">{report.original_image_accessible?'Chargement…':'Original non accessible avec vos permissions.'}</div>}</div></div>{report.difference_map_base64&&<div className="panel heatmap-panel"><h2>Carte de chaleur des différences</h2><img className="heatmap-image" src={`data:image/png;base64,${report.difference_map_base64}`} alt="Carte des différences calculée après alignement"/></div>}{report.alerts?.length>0&&<div className="panel alert-panel"><h2>Alertes à examiner</h2><ul>{report.alerts.map((alert,i)=><li key={i}>{alert}</li>)}</ul></div>}<div className="report-actions">{pdfError&&<span className="error">{pdfError}</span>}<button className="primary" onClick={downloadPdf} disabled={!report.verification_id}><Activity size={17}/> Exporter en PDF</button><button className="secondary" onClick={onHistory}>Historique</button></div></>
}
function AdminPage({token}:{token:string}) {
  const [overview,setOverview]=useState<any>(null); const [error,setError]=useState('')
  useEffect(()=>{fetch(`${API}/admin/overview`,{headers:{Authorization:`Bearer ${token}`}}).then(r=>r.ok?r.json():Promise.reject()).then(setOverview).catch(()=>setError('Accès administrateur ou service indisponible.'))},[token])
  return <section className="content"><div className="welcome"><div><div className="eyebrow">ADMINISTRATION</div><h1>État de la plateforme</h1><p>Comptes, contenus et contrôle du registre.</p></div></div>{error&&<div className="error">{error}</div>}{overview&&<><div className="stats"><article><span className="stat-icon blue"><Users/></span><small>Comptes</small><strong>{overview.users}</strong></article><article><span className="stat-icon cyan"><Library/></span><small>Contenus</small><strong>{overview.contents}</strong></article><article><span className="stat-icon green"><History/></span><small>Vérifications</small><strong>{overview.verifications}</strong></article></div><div className="panel"><h2>Intégrité du registre</h2><span className={`proof-badge ${overview.registry.valid?'valid':'invalid'}`}>{overview.registry.valid?'Registre intègre':'Anomalies détectées'}</span><p>{overview.registry.entries_checked} entrées examinées · tête {overview.registry.head_hash||'vide'}</p>{overview.registry.problems.map((problem:any,i:number)=><p className="error" key={i}>Entrée {problem.entry_id} : {problem.issue}</p>)}</div></>}</section>
}
