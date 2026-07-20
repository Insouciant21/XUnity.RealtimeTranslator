import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Archive,
  BookKey,
  BookOpen,
  CheckCircle2,
  Eye,
  EyeOff,
  ExternalLink,
  FileText,
  FolderOpen,
  Gamepad2,
  Gauge,
  Languages,
  ListFilter,
  ListPlus,
  Play,
  Plus,
  Save,
  Search,
  ServerCog,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react';

const query = new URLSearchParams(window.location.search);
const sessionToken = query.get('token') || sessionStorage.getItem('xunity-translator-token') || '';
if (sessionToken) sessionStorage.setItem('xunity-translator-token', sessionToken);
history.replaceState({}, '', window.location.pathname);

const categoryLabels = {
  character: '角色',
  place: '地点',
  item: '物品',
  organization: '组织',
  title: '头衔',
  skill: '技能',
  concept: '设定',
  other: '其他',
};

const navigation = [
  { id: 'overview', label: '运行概览', icon: Gauge },
  { id: 'api', label: '模型接口', icon: ServerCog },
  { id: 'glossary', label: '术语工作台', icon: BookKey },
  { id: 'xunity', label: 'XUnity', icon: SlidersHorizontal },
];

const frameworkLabels = {
  EnableIMGUI: 'IMGUI',
  EnableUGUI: 'UGUI',
  EnableNGUI: 'NGUI',
  EnableTextMeshPro: 'TextMeshPro',
  EnableTextMesh: 'TextMesh',
  EnableFairyGUI: 'FairyGUI',
  EnableGUIText: 'GUIText',
  EnableSuperTextMesh: 'SuperTextMesh',
  EnableTextElement: 'TextElement',
  EnableUIElements: 'UIElements',
};

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      'X-XUnity-Translator-Token': sessionToken,
      ...(options.headers || {}),
    },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function formatBytes(value) {
  if (!value) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let size = value;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size.toFixed(index ? 1 : 0)} ${units[index]}`;
}

async function readUploadedText(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes);
  if (bytes[0] === 0xfe && bytes[1] === 0xff) return new TextDecoder('utf-16be').decode(bytes);
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder('shift_jis').decode(bytes);
  }
}

function Button({ children, icon: Icon, variant = 'secondary', busy = false, ...props }) {
  return (
    <button className={`btn ${variant}`} disabled={busy || props.disabled} {...props}>
      {busy ? <span>处理中...</span> : <>{Icon && <Icon aria-hidden="true" />}{children}</>}
    </button>
  );
}

function IconButton({ icon: Icon, label, ...props }) {
  return (
    <button className="icon-btn" title={label} aria-label={label} {...props}>
      <Icon aria-hidden="true" />
    </button>
  );
}

function Switch({ checked, onChange, label }) {
  return (
    <label className="switch-row">
      <span>{label}</span>
      <input className="switch" type="checkbox" checked={Boolean(checked)} onChange={onChange} />
    </label>
  );
}

function PanelHeading({ eyebrow, title, children, className = '' }) {
  return (
    <div className={`panel-heading ${className}`}>
      <div><p className="eyebrow">{eyebrow}</p><h2>{title}</h2></div>
      {children}
    </div>
  );
}

function Toast({ toast }) {
  return (
    <div className={`toast ${toast ? 'is-visible' : ''} ${toast?.error ? 'is-error' : ''}`} role="status" aria-live="polite">
      <CheckCircle2 aria-hidden="true" />
      <span>{toast?.message || ''}</span>
    </div>
  );
}

function ExtractionDialog({
  open,
  onClose,
  settings,
  setSettings,
  file,
  setFile,
  defaultLocalPath,
  stage,
  progress,
  results,
  selected,
  setSelected,
  autoApplied,
  onStart,
  onMerge,
  onUpdateResult,
  busy,
}) {
  const dialogRef = useRef(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  const update = (key, value) => setSettings(current => ({ ...current, [key]: value }));
  const toggleCategory = category => setSettings(current => ({
    ...current,
    categories: current.categories.includes(category)
      ? current.categories.filter(item => item !== category)
      : [...current.categories, category],
  }));
  const allSelected = results.length > 0 && selected.size === results.length;

  return (
    <dialog ref={dialogRef} className="dialog extract-dialog" onCancel={onClose} onClose={onClose}>
      <div className="dialog-shell">
        <header>
          <div><p className="eyebrow">Source → LLM → Glossary</p><h2>LLM 自动抽取术语</h2></div>
          <IconButton icon={X} label="关闭" onClick={onClose} />
        </header>
        <div className="dialog-body">
          {stage === 'settings' && (
            <div className="extract-settings">
              <div className="extract-source">
                <span className="field-label">文本来源</span>
                <div className="source-mode" role="group" aria-label="文本来源">
                  <button type="button" aria-pressed={settings.sourceMode === 'upload'} className={settings.sourceMode === 'upload' ? 'is-active' : ''} onClick={() => update('sourceMode', 'upload')}><Upload aria-hidden="true" />上传 TXT</button>
                  <button type="button" aria-pressed={settings.sourceMode === 'local'} className={settings.sourceMode === 'local' ? 'is-active' : ''} onClick={() => update('sourceMode', 'local')}><FolderOpen aria-hidden="true" />本地路径</button>
                </div>
                {settings.sourceMode === 'upload' ? (
                  <div className="upload-row">
                    <label className="file-select"><Upload aria-hidden="true" /><span>选择 TXT</span><input type="file" accept=".txt,text/plain" onChange={event => setFile(event.target.files?.[0] || null)} /></label>
                    <span className="selected-file">{file ? `${file.name} · ${formatBytes(file.size)}` : '尚未选择文件'}</span>
                  </div>
                ) : (
                  <div className="local-path-row">
                    <input type="text" aria-label="本地 TXT 路径" value={settings.localFilePath} placeholder="D:\\文本\\game-source.txt" onChange={event => update('localFilePath', event.target.value)} />
                    <Button icon={FolderOpen} onClick={() => update('localFilePath', defaultLocalPath)}>使用当前翻译缓存</Button>
                  </div>
                )}
              </div>
              <fieldset className="category-picker">
                <legend>提取类型</legend>
                <div>
                  {Object.entries(categoryLabels).map(([key, label]) => (
                    <label key={key}><input type="checkbox" checked={settings.categories.includes(key)} onChange={() => toggleCategory(key)} /><span>{label}</span></label>
                  ))}
                </div>
              </fieldset>
              <label><span>源语言策略</span><select aria-label="术语源语言策略" value={settings.languagePolicy} onChange={event => update('languagePolicy', event.target.value)}><option value="auto">自动检测</option><option value="ja">日语</option><option value="generic">通用</option></select></label>
              <label><span>最低复用次数</span><input type="number" min="1" max="20" value={settings.minimumSupport} onChange={event => update('minimumSupport', Number(event.target.value))} /></label>
              <label><span>最低提取置信度</span><input type="number" min="0" max="1" step="0.05" value={settings.minimumConfidence} onChange={event => update('minimumConfidence', Number(event.target.value))} /></label>
              <label><span>每批候选</span><input type="number" min="4" max="48" value={settings.batchSize} onChange={event => update('batchSize', Number(event.target.value))} /></label>
              <Switch label="自动加入高置信度结果" checked={settings.autoApply} onChange={event => update('autoApply', event.target.checked)} />
              <label><span>自动加入阈值</span><input type="number" min="0.7" max="1" step="0.01" value={settings.autoApplyThreshold} onChange={event => update('autoApplyThreshold', Number(event.target.value))} /></label>
            </div>
          )}
          {stage === 'progress' && (
            <div className="extract-progress">
              <div className="progress-track"><span style={{ width: `${Math.max(4, progress.ratio * 100)}%` }} /></div>
              <strong>{progress.message}</strong>
            </div>
          )}
          {stage === 'results' && (
            <div className="extract-results">
              <div className="result-toolbar">
                <span>{results.length} 个 AI 结果{autoApplied ? ` · 已自动加入 ${autoApplied}` : ''}</span>
                <Button onClick={() => setSelected(allSelected ? new Set() : new Set(results.map((_, index) => index)))}>
                  {allSelected ? '取消全选' : '全选'}
                </Button>
              </div>
              <div className="ai-result-list">
                {results.map((term, index) => (
                  <div className="ai-result" key={`${term.source}-${index}`}>
                    <input
                      type="checkbox"
                      checked={selected.has(index)}
                      onChange={event => setSelected(current => {
                        const next = new Set(current);
                        if (event.target.checked) next.add(index); else next.delete(index);
                        return next;
                      })}
                    />
                    <div><strong>{term.source}</strong><small>{categoryLabels[term.category] || term.category}</small></div>
                    <label className="ai-target-field"><span>统一译名</span><input type="text" value={term.target || ''} onChange={event => onUpdateResult(index, event.target.value)} /></label>
                    <div><small>{term.reason || '仅依据原文提取，译文可手动校正'}</small></div>
                    <div className="score">{Math.round(term.confidence * 100)}%</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
        <footer>
          <Button variant="ghost" onClick={onClose}>关闭</Button>
          {stage === 'settings' && <Button variant="primary" icon={Sparkles} busy={busy} onClick={onStart}>开始抽取</Button>}
          {stage === 'results' && <Button variant="primary" icon={ListPlus} busy={busy} onClick={onMerge}>加入所选术语</Button>}
        </footer>
      </div>
    </dialog>
  );
}

function AlignmentDialog({
  open,
  onClose,
  settings,
  setSettings,
  stage,
  progress,
  results,
  selected,
  setSelected,
  stats,
  cacheLines,
  enabledTerms,
  onStart,
  onApply,
  onUpdateResult,
  busy,
}) {
  const dialogRef = useRef(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  const update = (key, value) => setSettings(current => ({ ...current, [key]: value }));
  const allSelected = results.length > 0 && selected.size === results.length;

  return (
    <dialog ref={dialogRef} className="dialog alignment-dialog" onCancel={onClose} onClose={onClose}>
      <div className="dialog-shell">
        <header>
          <div><p className="eyebrow">Existing Glossary → AutoGeneratedTranslations</p><h2>LLM 对齐翻译缓存</h2></div>
          <IconButton icon={X} label="关闭" onClick={onClose} />
        </header>
        <div className="dialog-body">
          {stage === 'settings' && (
            <>
              <dl className="alignment-stats">
                <div><dt>缓存行</dt><dd>{cacheLines.toLocaleString()}</dd></div>
                <div><dt>启用术语</dt><dd>{enabledTerms.toLocaleString()}</dd></div>
              </dl>
              <div className="extract-settings">
                <label><span>最多处理不一致行</span><input type="number" min="12" max="1000" value={settings.candidateLimit} onChange={event => update('candidateLimit', Number(event.target.value))} /></label>
                <label><span>每批行数</span><input type="number" min="4" max="24" value={settings.batchSize} onChange={event => update('batchSize', Number(event.target.value))} /></label>
                <label><span>最低置信度</span><input type="number" min="0.7" max="1" step="0.01" value={settings.minimumConfidence} onChange={event => update('minimumConfidence', Number(event.target.value))} /></label>
              </div>
            </>
          )}
          {stage === 'progress' && (
            <div className="extract-progress">
              <div className="progress-track"><span style={{ width: `${Math.max(4, progress.ratio * 100)}%` }} /></div>
              <strong>{progress.message}</strong>
            </div>
          )}
          {stage === 'results' && (
            <div className="alignment-results">
              <div className="result-toolbar">
                <span>{results.length} 条 LLM 修订 · 本地发现 {stats.candidateTotal ?? 0} 条不一致{stats.backup ? ' · 分析前已备份' : ''}</span>
                <Button onClick={() => setSelected(allSelected ? new Set() : new Set(results.map((_, index) => index)))}>
                  {allSelected ? '取消全选' : '全选'}
                </Button>
              </div>
              <div className="alignment-result-list">
                {results.map((item, index) => (
                  <article className="alignment-result" key={`${item.lineNumber}-${index}`}>
                    <input type="checkbox" checked={selected.has(index)} aria-label={`选择第 ${item.lineNumber} 行`} onChange={event => setSelected(current => {
                      const next = new Set(current);
                      if (event.target.checked) next.add(index); else next.delete(index);
                      return next;
                    })} />
                    <div className="alignment-source"><strong>#{item.lineNumber} · 原文</strong><span>{item.source}</span><small>固定：{item.requiredTerms.map(term => `${term.source} → ${term.target}`).join(' · ')}</small></div>
                    <div className="alignment-copy"><label><span>当前译文</span><div>{item.currentTranslation}</div></label><label><span>LLM 修订</span><textarea rows="3" value={item.translation} onChange={event => onUpdateResult(index, event.target.value)} /></label></div>
                    <div className="score">{Math.round(item.confidence * 100)}%</div>
                  </article>
                ))}
              </div>
            </div>
          )}
        </div>
        <footer>
          <Button variant="ghost" onClick={onClose}>关闭</Button>
          {stage === 'settings' && <Button variant="primary" icon={FileText} busy={busy} onClick={onStart}>开始对齐</Button>}
          {stage === 'results' && <Button variant="primary" icon={Save} busy={busy} onClick={onApply}>写入所选修订</Button>}
        </footer>
      </div>
    </dialog>
  );
}

export default function App() {
  const [activeView, setActiveView] = useState('overview');
  const [state, setState] = useState(null);
  const [draft, setDraft] = useState(null);
  const [terms, setTerms] = useState([]);
  const [selectedTermIndices, setSelectedTermIndices] = useState(new Set());
  const [termSearch, setTermSearch] = useState('');
  const [termCategoryFilter, setTermCategoryFilter] = useState('all');
  const [toast, setToast] = useState(null);
  const [busy, setBusy] = useState('');
  const [showQwenKey, setShowQwenKey] = useState(false);
  const [showOpenAICompatibleKey, setShowOpenAICompatibleKey] = useState(false);
  const [showTerminologyKey, setShowTerminologyKey] = useState(false);
  const [testText, setTestText] = useState('「アリサ」は星見亭へ向かった。');
  const [testResult, setTestResult] = useState({ text: '尚未测试', latency: '-' });
  const [extractOpen, setExtractOpen] = useState(false);
  const [extractStage, setExtractStage] = useState('settings');
  const [extractProgress, setExtractProgress] = useState({ ratio: 0.04, message: '正在准备' });
  const [extractResults, setExtractResults] = useState([]);
  const [extractFile, setExtractFile] = useState(null);
  const [selectedResults, setSelectedResults] = useState(new Set());
  const [autoApplied, setAutoApplied] = useState(0);
  const [alignmentOpen, setAlignmentOpen] = useState(false);
  const [alignmentStage, setAlignmentStage] = useState('settings');
  const [alignmentProgress, setAlignmentProgress] = useState({ ratio: 0.04, message: '正在准备' });
  const [alignmentResults, setAlignmentResults] = useState([]);
  const [selectedAlignment, setSelectedAlignment] = useState(new Set());
  const [alignmentStats, setAlignmentStats] = useState({ candidateTotal: 0, candidateProcessed: 0 });
  const [alignmentSettings, setAlignmentSettings] = useState({
    candidateLimit: 120,
    batchSize: 12,
    minimumConfidence: 0.8,
  });
  const [extractSettings, setExtractSettings] = useState({
    sourceMode: 'upload',
    localFilePath: '',
    candidateLimit: 0,
    minimumSupport: 1,
    minimumConfidence: 0.5,
    categories: Object.keys(categoryLabels),
    languagePolicy: 'auto',
    batchSize: 24,
    autoApply: false,
    autoApplyThreshold: 0.9,
  });

  const notify = useCallback((message, error = false) => {
    setToast({ message, error });
    window.clearTimeout(notify.timer);
    notify.timer = window.setTimeout(() => setToast(null), 3400);
  }, []);

  const hydrate = useCallback(next => {
    setState(next);
    setTerms(next.terms || []);
    setSelectedTermIndices(new Set());
    setDraft({
      realtime: { ...next.realtime },
      qwen: { ...next.qwen, apiKey: '' },
      openAiCompatible: { ...next.openAiCompatible, apiKey: '' },
      terminologyAi: { ...next.terminologyAi, apiKey: '' },
      general: { ...next.general, frameworks: { ...next.general.frameworks } },
    });
  }, []);

  useEffect(() => {
    api('/api/state').then(hydrate).catch(error => notify(error.message, true));
  }, [hydrate, notify]);

  const realtime = draft?.realtime;
  const qwen = draft?.qwen;
  const openAiCompatible = draft?.openAiCompatible;
  const terminologyAi = draft?.terminologyAi;
  const general = draft?.general;
  const runtime = state?.runtime;
  const cache = state?.cache;
  const profileName = state?.profile?.displayName || 'XUnity Game';
  const currentTitle = navigation.find(item => item.id === activeView)?.label || '运行概览';
  const enabledTerms = terms.filter(term => term.enabled).length;
  const isOpenAICompatible = realtime?.provider === 'OpenAICompatible';
  const activeProvider = isOpenAICompatible ? openAiCompatible : qwen;
  const providerLabel = isOpenAICompatible ? 'OpenAI-compatible' : 'Qwen-MT';

  const updateRealtime = (key, value) => setDraft(current => ({ ...current, realtime: { ...current.realtime, [key]: value } }));
  const updateQwen = (key, value) => setDraft(current => ({ ...current, qwen: { ...current.qwen, [key]: value } }));
  const updateOpenAICompatible = (key, value) => setDraft(current => ({ ...current, openAiCompatible: { ...current.openAiCompatible, [key]: value } }));
  const updateTerminologyAi = (key, value) => setDraft(current => ({
    ...current,
    terminologyAi: { ...current.terminologyAi, [key]: value },
  }));
  const updateGeneral = (key, value) => setDraft(current => ({ ...current, general: { ...current.general, [key]: value } }));

  async function saveConfig(source = 'desktop') {
    if (!draft) return;
    setBusy(`save-${source}`);
    try {
      const next = await api('/api/config', { method: 'POST', body: JSON.stringify(draft) });
      hydrate(next);
      notify('配置已保存，游戏重启后应用');
    } catch (error) {
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  async function runAction(action) {
    try {
      const result = await api('/api/action', { method: 'POST', body: JSON.stringify({ action }) });
      if (action === 'backup') notify(`已备份：${result.target}`);
    } catch (error) {
      notify(error.message, true);
    }
  }

  async function saveTerms() {
    setBusy('terms');
    try {
      const result = await api('/api/terms', { method: 'POST', body: JSON.stringify({ terms }) });
      setTerms(result.terms);
      setState(current => ({ ...current, terms: result.terms, runtime: { ...current.runtime, termsCount: result.terms.length } }));
      notify('术语表已保存并可热重载');
    } catch (error) {
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  async function testApi() {
    setBusy('test');
    setTestResult({ text: '请求中...', latency: '-' });
    try {
      const result = await api('/api/test', {
        method: 'POST',
        body: JSON.stringify({
          provider: realtime.provider,
          baseUrl: activeProvider.baseUrl,
          model: activeProvider.model,
          apiKey: activeProvider.apiKey,
          temperature: activeProvider.temperature,
          maxTokens: activeProvider.maxTokens,
          useJsonMode: activeProvider.useJsonMode,
          domainPrompt: realtime.domainPrompt,
          text: testText,
        }),
      });
      setTestResult({ text: result.translation, latency: `${result.latencyMs.toLocaleString()} ms` });
      notify('接口测试成功');
    } catch (error) {
      setTestResult({ text: error.message, latency: '失败' });
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  function openExtraction() {
    setExtractStage('settings');
    setExtractProgress({ ratio: 0.04, message: '正在准备' });
    setExtractResults([]);
    setSelectedResults(new Set());
    setAutoApplied(0);
    setExtractOpen(true);
  }

  function openAlignment() {
    setAlignmentStage('settings');
    setAlignmentProgress({ ratio: 0.04, message: '正在准备' });
    setAlignmentResults([]);
    setSelectedAlignment(new Set());
    setAlignmentStats({ candidateTotal: 0, candidateProcessed: 0 });
    setAlignmentOpen(true);
  }

  async function pollExtraction(identifier) {
    while (true) {
      const job = await api(`/api/terminology/jobs/${identifier}`);
      setExtractProgress({
        ratio: job.total ? Math.min(1, job.progress / job.total) : 0.04,
        message: job.message,
      });
      if (job.status === 'failed') throw new Error(job.error || '术语抽取失败');
      if (job.status === 'completed') return job;
      await new Promise(resolve => window.setTimeout(resolve, 900));
    }
  }

  async function pollAlignment(identifier) {
    while (true) {
      const job = await api(`/api/jobs/${identifier}`);
      setAlignmentProgress({
        ratio: job.total ? Math.min(1, job.progress / job.total) : 0.04,
        message: job.message,
      });
      if (job.meta) setAlignmentStats(job.meta);
      if (job.status === 'failed') throw new Error(job.error || '翻译缓存术语对齐失败');
      if (job.status === 'completed') return job;
      await new Promise(resolve => window.setTimeout(resolve, 900));
    }
  }

  async function startExtraction() {
    setBusy('extract');
    setExtractStage('progress');
    try {
      if (!extractSettings.categories.length) throw new Error('至少选择一种术语类型');
      if (extractSettings.sourceMode === 'upload' && !extractFile) throw new Error('请选择要提取的 TXT 文件');
      if (extractSettings.sourceMode === 'upload' && extractFile.size > 32 * 1024 * 1024) throw new Error('TXT 文件不能超过 32 MB');
      if (extractSettings.sourceMode === 'local' && !extractSettings.localFilePath.trim()) throw new Error('请输入本地 TXT 文件路径');
      const source = extractSettings.sourceMode === 'upload'
        ? {
            uploadedFileName: extractFile?.name || '',
            uploadedText: extractFile ? await readUploadedText(extractFile) : '',
          }
        : { localFilePath: extractSettings.localFilePath.trim() };
      const job = await api('/api/terminology/extract', {
        method: 'POST',
        body: JSON.stringify({
          baseUrl: terminologyAi.baseUrl,
          apiKey: terminologyAi.apiKey,
          model: terminologyAi.model,
          useJsonMode: terminologyAi.useJsonMode,
          sourceLanguage: general.fromLanguage,
          targetLanguage: general.language,
          ...extractSettings,
          ...source,
        }),
      });
      const completed = await pollExtraction(job.id);
      const results = completed.result || [];
      setExtractResults(results);
      setSelectedResults(new Set(results.map((_, index) => index)));
      setAutoApplied(completed.autoApplied || 0);
      if (completed.autoApplied) hydrate(await api('/api/state'));
      setExtractStage('results');
    } catch (error) {
      setExtractStage('settings');
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  async function mergeAiTerms() {
    const selected = extractResults.filter((_, index) => selectedResults.has(index));
    if (!selected.length) return notify('没有选择术语', true);
    if (selected.some(term => !String(term.target || '').trim())) return notify('请为所选术语填写译文', true);
    setBusy('merge');
    try {
      const result = await api('/api/terms/merge', { method: 'POST', body: JSON.stringify({ terms: selected }) });
      setTerms(result.terms);
      setState(current => ({ ...current, terms: result.terms, runtime: { ...current.runtime, termsCount: result.terms.length } }));
      notify(`已合并 ${result.changed} 个术语${result.skipped ? `，跳过 ${result.skipped} 个已存在术语` : ''}`);
      setExtractOpen(false);
    } catch (error) {
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  async function startAlignment() {
    setBusy('alignment');
    setAlignmentStage('progress');
    try {
      const job = await api('/api/translation/alignment', {
        method: 'POST',
        body: JSON.stringify({
          baseUrl: terminologyAi.baseUrl,
          apiKey: terminologyAi.apiKey,
          model: terminologyAi.model,
          useJsonMode: terminologyAi.useJsonMode,
          ...alignmentSettings,
        }),
      });
      const completed = await pollAlignment(job.id);
      setAlignmentStats(completed.meta || {});
      const results = completed.result || [];
      setAlignmentResults(results);
      setSelectedAlignment(new Set(results.map((_, index) => index)));
      setAlignmentStage('results');
    } catch (error) {
      setAlignmentStage('settings');
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  async function applyAlignment() {
    const selected = alignmentResults.filter((_, index) => selectedAlignment.has(index));
    if (!selected.length) return notify('没有选择缓存修订', true);
    setBusy('alignment-apply');
    try {
      const result = await api('/api/translation/alignment/apply', {
        method: 'POST',
        body: JSON.stringify({ changes: selected }),
      });
      setState(current => ({ ...current, cache: result.cache }));
      if (result.conflicts?.length) {
        notify(`已写入 ${result.applied} 行，${result.conflicts.length} 行因缓存变化未写入`, true);
      } else {
        notify(`已写入 ${result.applied} 行，原文件已备份`);
        setAlignmentOpen(false);
      }
    } catch (error) {
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  const visibleTerms = useMemo(() => {
    const lowered = termSearch.trim().toLocaleLowerCase();
    return terms.map((term, index) => ({ term, index })).filter(({ term }) => {
      const category = term.category || 'other';
      const matchesCategory = termCategoryFilter === 'all' || category === termCategoryFilter;
      const matchesSearch = !lowered
        || String(term.source || '').toLocaleLowerCase().includes(lowered)
        || String(term.target || '').toLocaleLowerCase().includes(lowered);
      return matchesCategory && matchesSearch;
    });
  }, [terms, termSearch, termCategoryFilter]);

  const allVisibleTermsSelected = visibleTerms.length > 0
    && visibleTerms.every(({ index }) => selectedTermIndices.has(index));

  function toggleVisibleTermSelection(checked) {
    setSelectedTermIndices(current => {
      const next = new Set(current);
      visibleTerms.forEach(({ index }) => {
        if (checked) next.add(index); else next.delete(index);
      });
      return next;
    });
  }

  async function bulkTerms(action) {
    const sources = [...selectedTermIndices]
      .map(index => terms[index]?.source)
      .filter(source => String(source || '').trim());
    if (!sources.length) return notify('没有选择术语', true);
    if (action === 'delete' && !window.confirm(`确定删除选中的 ${sources.length} 个术语吗？`)) return;
    setBusy(`terms-${action}`);
    try {
      const result = await api('/api/terms/bulk', {
        method: 'POST',
        body: JSON.stringify({ action, sources }),
      });
      setTerms(result.terms);
      setState(current => ({ ...current, terms: result.terms, runtime: { ...current.runtime, termsCount: result.terms.length } }));
      setSelectedTermIndices(new Set());
      const labels = { delete: '删除', enable: '启用', disable: '停用' };
      notify(`已${labels[action] || '处理'} ${result.changed} 个术语`);
    } catch (error) {
      notify(error.message, true);
    } finally {
      setBusy('');
    }
  }

  function updateTerm(index, field, value) {
    setTerms(current => current.map((term, termIndex) => termIndex === index ? { ...term, [field]: value } : term));
  }

  if (!draft || !state) {
    return (
      <div className="loading-screen">
        <Languages aria-hidden="true" />
        <strong>正在读取实时翻译配置</strong>
      </div>
    );
  }

  return (
    <>
      <div className="app-shell">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-mark"><Languages aria-hidden="true" /></div>
            <div><strong>XUnity</strong><span>Realtime Translator</span></div>
          </div>
          <nav aria-label="主导航">
            {navigation.map(item => {
              const Icon = item.icon;
              return (
                <button key={item.id} className={`nav-item ${activeView === item.id ? 'is-active' : ''}`} onClick={() => setActiveView(item.id)}>
                  <Icon aria-hidden="true" /><span>{item.label}</span>
                  {item.id === 'glossary' && <b>{terms.length}</b>}
                </button>
              );
            })}
          </nav>
          <div className="sidebar-status">
            <span className={`status-dot ${runtime.pluginInstalled ? 'ok' : ''}`} />
            <div><strong>{runtime.pluginInstalled ? '端点就绪' : '端点缺失'}</strong><span>{activeProvider.model}</span></div>
          </div>
        </aside>

        <main className="main-area">
          <header className="topbar">
            <div><p className="eyebrow">{profileName}</p><h1>{currentTitle}</h1></div>
            <div className="top-actions">
              <Button icon={Play} onClick={() => runAction('patch-run')}>Patch &amp; Run</Button>
              <Button variant="primary" icon={Save} busy={busy === 'save-desktop'} onClick={() => saveConfig('desktop')}>保存配置</Button>
            </div>
          </header>

          <div className="content">
            <div className="mobile-commandbar">
              <Button icon={Play} onClick={() => runAction('patch-run')}>Patch &amp; Run</Button>
              <Button variant="primary" icon={Save} busy={busy === 'save-mobile'} onClick={() => saveConfig('mobile')}>保存配置</Button>
            </div>

            {activeView === 'overview' && (
              <section className="view is-active">
                <div className="metric-grid">
                  <article className="metric"><span>端点</span><strong>{state.general.endpoint || '未设置'}</strong><small>{runtime.pluginInstalled ? 'Translator DLL 已部署' : 'Translator DLL 缺失'}</small></article>
                  <article className="metric"><span>实时模型</span><strong>{activeProvider.model}</strong><small>{providerLabel} · 并发 {realtime.maxConcurrency}</small></article>
                  <article className="metric"><span>术语</span><strong>{enabledTerms.toLocaleString()}</strong><small>启用条目</small></article>
                  <article className="metric"><span>本地缓存</span><strong>{cache.lines.toLocaleString()}</strong><small>{formatBytes(cache.size)}</small></article>
                </div>
                <div className="two-column">
                  <section className="panel">
                    <PanelHeading eyebrow="Runtime" title="实时翻译"><span className={`badge ${runtime.pluginInstalled ? 'green' : ''}`}>{runtime.pluginInstalled ? '可运行' : '未部署'}</span></PanelHeading>
                    <div className="settings-list">
                      <label><span>最大并发</span><input type="number" min="1" max="1024" value={realtime.maxConcurrency} onChange={event => updateRealtime('maxConcurrency', Number(event.target.value))} /></label>
                      <label><span>失败重试次数</span><input type="number" min="0" max="30" value={realtime.maxRetries} onChange={event => updateRealtime('maxRetries', Number(event.target.value))} /></label>
                      <label><span>连续错误上限</span><input type="number" min="5" max="100000" value={realtime.maxConsecutiveErrors} onChange={event => updateRealtime('maxConsecutiveErrors', Number(event.target.value))} /></label>
                      <label><span>单次术语上限</span><input type="number" min="0" max="256" value={realtime.maxTermsPerRequest} onChange={event => updateRealtime('maxTermsPerRequest', Number(event.target.value))} /></label>
                      <label><span>当前提供商</span><strong>{providerLabel}</strong></label>
                      <Switch label="术语干预" checked={realtime.useTerminology} onChange={event => updateRealtime('useTerminology', event.target.checked)} />
                      <Switch label="LLM 请求日志" checked={realtime.debugLogging} onChange={event => updateRealtime('debugLogging', event.target.checked)} />
                    </div>
                  </section>
                  <section className="panel">
                    <PanelHeading eyebrow="Cache" title="缓存状态"><IconButton icon={ExternalLink} label="打开翻译缓存" onClick={() => runAction('open-translation')} /></PanelHeading>
                    <dl className="diagnostic-list">
                      <div><dt>翻译行</dt><dd>{cache.lines.toLocaleString()}</dd></div>
                      <div><dt>格式异常</dt><dd>{(cache.malformed ?? 0).toLocaleString()}</dd></div>
                      <div><dt>重复字符结果</dt><dd>{(cache.suspiciousRepeated ?? 0).toLocaleString()}</dd></div>
                      <div><dt>最后更新</dt><dd>{cache.updatedAt ? new Date(cache.updatedAt).toLocaleString() : '-'}</dd></div>
                    </dl>
                  </section>
                </div>
                <section className="panel action-strip">
                  <button className="action-tile" onClick={() => runAction('launch-game')}><Gamepad2 /><span>直接启动游戏</span></button>
                  <button className="action-tile" onClick={() => runAction('open-auto-translator')}><FolderOpen /><span>AutoTranslator</span></button>
                  <button className="action-tile" onClick={() => runAction('open-translation')}><FileText /><span>翻译缓存</span></button>
                  <button className="action-tile" onClick={() => runAction('backup')}><Archive /><span>备份 Config.ini</span></button>
                </section>
              </section>
            )}

            {activeView === 'api' && (
              <section className="view is-active">
                <section className="panel form-panel">
                  <PanelHeading eyebrow="RealtimeTranslate" title="实时翻译接口"><span className="badge green">Single Endpoint</span></PanelHeading>
                  <div className="provider-selector">
                    <span>翻译提供商</span>
                    <div className="provider-segment" role="radiogroup" aria-label="实时翻译提供商">
                      <button type="button" role="radio" aria-checked={!isOpenAICompatible} className={!isOpenAICompatible ? 'is-active' : ''} onClick={() => updateRealtime('provider', 'QwenMT')}>Qwen-MT</button>
                      <button type="button" role="radio" aria-checked={isOpenAICompatible} className={isOpenAICompatible ? 'is-active' : ''} onClick={() => updateRealtime('provider', 'OpenAICompatible')}>OpenAI-compatible</button>
                    </div>
                  </div>
                  <div className="form-grid">
                    {!isOpenAICompatible ? (
                      <>
                        <label className="span-2"><span>Base URL</span><input type="url" autoComplete="off" value={qwen.baseUrl} onChange={event => updateQwen('baseUrl', event.target.value)} /></label>
                        <label><span>实时翻译模型</span><select value={qwen.model} onChange={event => updateQwen('model', event.target.value)}><option>qwen-mt-flash</option><option>qwen-mt-lite</option><option>qwen-mt-turbo</option><option>qwen-mt-plus</option></select></label>
                        <label><span>固定随机种子</span><input type="number" min="0" value={qwen.seed} onChange={event => updateQwen('seed', Number(event.target.value))} /></label>
                        <label className="span-2"><span>Qwen API Key</span><div className="password-field"><input type={showQwenKey ? 'text' : 'password'} autoComplete="new-password" placeholder={qwen.apiKeyConfigured ? '保留当前密钥' : '输入 API Key'} value={qwen.apiKey} onChange={event => updateQwen('apiKey', event.target.value)} /><IconButton icon={showQwenKey ? EyeOff : Eye} label="显示或隐藏 Qwen 密钥" onClick={() => setShowQwenKey(current => !current)} /></div><small>{qwen.apiKeyConfigured ? `当前：${qwen.apiKeyHint}` : '尚未配置'}</small></label>
                        <label><span>Temperature</span><input type="number" min="0" max="1.99" step="0.05" value={qwen.temperature} onChange={event => updateQwen('temperature', Number(event.target.value))} /></label>
                        <label><span>Max Tokens</span><input type="number" min="64" max="8192" value={qwen.maxTokens} onChange={event => updateQwen('maxTokens', Number(event.target.value))} /></label>
                      </>
                    ) : (
                      <>
                        <label className="span-2"><span>Base URL</span><input type="url" autoComplete="off" placeholder="https://provider.example/v1" value={openAiCompatible.baseUrl} onChange={event => updateOpenAICompatible('baseUrl', event.target.value)} /></label>
                        <label><span>实时翻译模型</span><input aria-label="OpenAI-compatible 实时翻译模型" value={openAiCompatible.model} onChange={event => updateOpenAICompatible('model', event.target.value)} placeholder="模型名称" /></label>
                        <Switch label="JSON response_format" checked={openAiCompatible.useJsonMode} onChange={event => updateOpenAICompatible('useJsonMode', event.target.checked)} />
                        <label className="span-2"><span>API Key</span><div className="password-field"><input type={showOpenAICompatibleKey ? 'text' : 'password'} autoComplete="new-password" placeholder={openAiCompatible.apiKeyConfigured ? '保留当前密钥' : '输入 API Key'} value={openAiCompatible.apiKey} onChange={event => updateOpenAICompatible('apiKey', event.target.value)} /><IconButton icon={showOpenAICompatibleKey ? EyeOff : Eye} label="显示或隐藏 OpenAI-compatible 实时翻译密钥" onClick={() => setShowOpenAICompatibleKey(current => !current)} /></div><small>{openAiCompatible.apiKeyConfigured ? `当前：${openAiCompatible.apiKeyHint}` : '尚未配置'}</small></label>
                        <label><span>Temperature</span><input type="number" min="0" max="2" step="0.05" value={openAiCompatible.temperature} onChange={event => updateOpenAICompatible('temperature', Number(event.target.value))} /></label>
                        <label><span>Max Tokens</span><input type="number" min="64" max="8192" value={openAiCompatible.maxTokens} onChange={event => updateOpenAICompatible('maxTokens', Number(event.target.value))} /></label>
                      </>
                    )}
                    <label className="span-2"><span>领域提示（英文）</span><textarea rows="5" value={realtime.domainPrompt} onChange={event => updateRealtime('domainPrompt', event.target.value)} /></label>
                  </div>
                </section>
                <section className="panel form-panel terminology-api-panel">
                  <PanelHeading eyebrow="OpenAI-compatible API" title="术语提取接口"><span className="badge green">Chat Completions</span></PanelHeading>
                  <div className="form-grid">
                    <label className="span-2"><span>Base URL</span><input type="url" autoComplete="off" value={terminologyAi.baseUrl} onChange={event => updateTerminologyAi('baseUrl', event.target.value)} /></label>
                    <label><span>术语提取模型</span><input aria-label="OpenAI-compatible 术语提取模型" value={terminologyAi.model} onChange={event => updateTerminologyAi('model', event.target.value)} placeholder="模型名称" /></label>
                    <Switch label="JSON response_format" checked={terminologyAi.useJsonMode} onChange={event => updateTerminologyAi('useJsonMode', event.target.checked)} />
                    <label className="span-2"><span>API Key</span><div className="password-field"><input type={showTerminologyKey ? 'text' : 'password'} autoComplete="new-password" placeholder={terminologyAi.apiKeyConfigured ? '保留当前密钥' : '输入 API Key'} value={terminologyAi.apiKey} onChange={event => updateTerminologyAi('apiKey', event.target.value)} /><IconButton icon={showTerminologyKey ? EyeOff : Eye} label="显示或隐藏术语 API 密钥" onClick={() => setShowTerminologyKey(current => !current)} /></div><small>{terminologyAi.apiKeyConfigured ? `当前：${terminologyAi.apiKeyHint}` : '尚未配置'}</small></label>
                  </div>
                </section>
                <section className="panel test-panel">
                  <PanelHeading eyebrow="Latency" title="接口实测"><Button icon={Activity} busy={busy === 'test'} onClick={testApi}>发送测试</Button></PanelHeading>
                  <div className="test-layout">
                    <label><span>源语言测试文本</span><textarea rows="4" value={testText} onChange={event => setTestText(event.target.value)} /></label>
                    <div className="test-output"><span>返回结果</span><p>{testResult.text}</p><strong>{testResult.latency}</strong></div>
                  </div>
                </section>
              </section>
            )}

            {activeView === 'glossary' && (
              <section className="view is-active">
                <section className="panel glossary-panel">
                  <PanelHeading eyebrow="Terminology" title="术语表" className="glossary-heading">
                    <div className="panel-actions">
                      <div className="search-field"><Search aria-hidden="true" /><input type="search" placeholder="搜索术语" value={termSearch} onChange={event => setTermSearch(event.target.value)} /></div>
                      <div className="category-filter">
                        <ListFilter aria-hidden="true" />
                        <select aria-label="按类型筛选术语" value={termCategoryFilter} onChange={event => setTermCategoryFilter(event.target.value)}>
                          <option value="all">全部类型</option>
                          {Object.entries(categoryLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                        </select>
                      </div>
                      <Button icon={Plus} onClick={() => setTerms(current => [{ source: '', target: '', category: 'other', enabled: true, confidence: 1, origin: 'manual', reason: '' }, ...current])}>新增</Button>
                      <Button variant="primary" icon={Sparkles} onClick={openExtraction}>AI 提取术语</Button>
                    </div>
                  </PanelHeading>
                  {selectedTermIndices.size > 0 && (
                    <div className="bulk-toolbar">
                      <span>已选择 {selectedTermIndices.size} 个术语</span>
                      <div className="bulk-toolbar-actions">
                        <Button icon={CheckCircle2} busy={busy === 'terms-enable'} onClick={() => bulkTerms('enable')}>批量启用</Button>
                        <Button icon={EyeOff} busy={busy === 'terms-disable'} onClick={() => bulkTerms('disable')}>批量停用</Button>
                        <Button variant="danger" icon={Trash2} busy={busy === 'terms-delete'} onClick={() => bulkTerms('delete')}>批量删除</Button>
                      </div>
                    </div>
                  )}
                  <div className="table-wrap">
                    <table className="term-table">
                      <thead><tr><th className="select-col"><input type="checkbox" checked={allVisibleTermsSelected} onChange={event => toggleVisibleTermSelection(event.target.checked)} aria-label="选择当前显示的术语" /></th><th className="check-col">启用</th><th>源语言原词</th><th>固定译名</th><th>类型</th><th>来源 / 置信度</th><th className="action-col" /></tr></thead>
                      <tbody>
                        {visibleTerms.map(({ term, index }) => (
                          <tr key={index}>
                            <td className="select-col"><input type="checkbox" checked={selectedTermIndices.has(index)} onChange={event => setSelectedTermIndices(current => { const next = new Set(current); if (event.target.checked) next.add(index); else next.delete(index); return next; })} aria-label={`选择术语 ${term.source || '未命名'}`} /></td>
                            <td className="check-col"><input type="checkbox" checked={term.enabled} onChange={event => updateTerm(index, 'enabled', event.target.checked)} /></td>
                            <td><input type="text" value={term.source} onChange={event => updateTerm(index, 'source', event.target.value)} /></td>
                            <td><input type="text" value={term.target} onChange={event => updateTerm(index, 'target', event.target.value)} /></td>
                            <td><select value={term.category || 'other'} onChange={event => updateTerm(index, 'category', event.target.value)}>{Object.entries(categoryLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></td>
                            <td><span className="term-origin">{term.origin || 'manual'}</span><span className="confidence">{Math.round((term.confidence ?? 1) * 100)}%</span></td>
                            <td><IconButton icon={Trash2} label="删除术语" onClick={() => setTerms(current => current.filter((_, termIndex) => termIndex !== index))} /></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <div className={`empty-state ${visibleTerms.length === 0 ? 'is-visible' : ''}`}><BookOpen aria-hidden="true" /><strong>{terms.length ? '没有符合筛选条件的术语' : '术语表为空'}</strong></div>
                  </div>
                  <footer className="panel-footer"><span>{visibleTerms.length === terms.length ? `${terms.length} 个术语` : `显示 ${visibleTerms.length} / ${terms.length} 个术语`} · {enabledTerms} 个启用</span><Button icon={Save} busy={busy === 'terms'} onClick={saveTerms}>保存术语表</Button></footer>
                </section>
                <section className="panel alignment-launch-panel">
                  <PanelHeading eyebrow="Cache Alignment" title="术语对齐翻译缓存"><span className="badge">LLM Review</span></PanelHeading>
                  <dl className="alignment-launch-stats">
                    <div><dt>输入缓存</dt><dd>{cache.lines.toLocaleString()} 行</dd></div>
                    <div><dt>启用术语</dt><dd>{enabledTerms.toLocaleString()} 条</dd></div>
                    <div><dt>输出</dt><dd>单独写回修订译文</dd></div>
                  </dl>
                  <div className="panel-footer"><span>不会修改术语库</span><Button icon={FileText} onClick={openAlignment}>对齐翻译缓存</Button></div>
                </section>
              </section>
            )}

            {activeView === 'xunity' && (
              <section className="view is-active">
                <div className="two-column xunity-grid">
                  <section className="panel form-panel">
                    <PanelHeading eyebrow="General" title="语言与字体" />
                    <div className="form-grid compact">
                      <label><span>目标语言</span><input list="targetLanguageCodes" value={general.language} onChange={event => updateGeneral('language', event.target.value)} /><datalist id="targetLanguageCodes"><option value="zh_cn" /><option value="zh_tw" /><option value="en" /><option value="ja" /><option value="ko" /></datalist></label>
                      <label><span>源语言</span><input list="sourceLanguageCodes" value={general.fromLanguage} onChange={event => updateGeneral('fromLanguage', event.target.value)} /><datalist id="sourceLanguageCodes"><option value="auto" /><option value="ja" /><option value="en" /><option value="ko" /><option value="zh_cn" /></datalist></label>
                      <label><span>普通字体</span><input value={general.overrideFont} onChange={event => updateGeneral('overrideFont', event.target.value)} /></label>
                      <label><span>TMP 字体</span><input value={general.overrideFontTmp} onChange={event => updateGeneral('overrideFontTmp', event.target.value)} /></label>
                      <label><span>单次最大字符</span><input type="number" min="32" max="5000" value={general.maxCharacters} onChange={event => updateGeneral('maxCharacters', Number(event.target.value))} /></label>
                    </div>
                  </section>
                  <section className="panel">
                    <PanelHeading eyebrow="Behaviour" title="翻译行为" />
                    <div className="toggle-grid">
                      {[
                        ['enableBatching', '批处理'],
                        ['useStaticTranslations', '本地缓存'],
                        ['enableUiResizing', 'UI 自动扩展'],
                        ['forceUiResizing', '强制扩展'],
                        ['textGetterCompatibility', 'TextGetter 兼容'],
                      ].map(([key, label]) => <Switch key={key} label={label} checked={general[key]} onChange={event => updateGeneral(key, event.target.checked)} />)}
                    </div>
                  </section>
                </div>
                <section className="panel">
                  <PanelHeading eyebrow="Hooks" title="文本框架" />
                  <div className="hook-grid">
                    {Object.entries(frameworkLabels).map(([key, label]) => (
                      <label key={key}><input type="checkbox" checked={Boolean(general.frameworks[key])} onChange={event => updateGeneral('frameworks', { ...general.frameworks, [key]: event.target.checked })} /><span>{label}</span></label>
                    ))}
                  </div>
                </section>
                <section className="panel">
                  <PanelHeading eyebrow="Paths" title="运行文件" />
                  <dl className="path-list">
                    <div><dt>Config.ini</dt><dd>{runtime.configPath}</dd></div>
                    <div><dt>翻译缓存</dt><dd>{runtime.translationPath}</dd></div>
                    <div><dt>Translator DLL</dt><dd>{runtime.pluginPath || '未找到'}</dd></div>
                    <div><dt>游戏</dt><dd>{runtime.gameExe || '未找到'}</dd></div>
                  </dl>
                </section>
              </section>
            )}
          </div>
        </main>
      </div>

      <ExtractionDialog
        open={extractOpen}
        onClose={() => setExtractOpen(false)}
        settings={extractSettings}
        setSettings={setExtractSettings}
        file={extractFile}
        setFile={setExtractFile}
        defaultLocalPath={state?.runtime?.translationPath || ''}
        stage={extractStage}
        progress={extractProgress}
        results={extractResults}
        selected={selectedResults}
        setSelected={setSelectedResults}
        autoApplied={autoApplied}
        onStart={startExtraction}
        onMerge={mergeAiTerms}
        onUpdateResult={(index, value) => setExtractResults(current => current.map((item, itemIndex) => itemIndex === index ? { ...item, target: value } : item))}
        busy={busy === 'extract' || busy === 'merge'}
      />
      <AlignmentDialog
        open={alignmentOpen}
        onClose={() => setAlignmentOpen(false)}
        settings={alignmentSettings}
        setSettings={setAlignmentSettings}
        stage={alignmentStage}
        progress={alignmentProgress}
        results={alignmentResults}
        selected={selectedAlignment}
        setSelected={setSelectedAlignment}
        stats={alignmentStats}
        cacheLines={cache.lines}
        enabledTerms={enabledTerms}
        onStart={startAlignment}
        onApply={applyAlignment}
        onUpdateResult={(index, value) => setAlignmentResults(current => current.map((item, itemIndex) => itemIndex === index ? { ...item, translation: value } : item))}
        busy={busy === 'alignment' || busy === 'alignment-apply'}
      />
      <Toast toast={toast} />
    </>
  );
}
