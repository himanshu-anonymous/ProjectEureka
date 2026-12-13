'use client';

import React, { useState, useEffect, useRef } from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { useDashboardStore } from '@/stores/dashboardStore';
import {
  Stack,
  KpiCard,
  DataTable,
  BarChart,
  LineChart,
  PieChart,
  GraphView,
  Callout,
  Heading,
  Text,
} from './OpenUILibrary';

interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  viewSpec?: any;
  status?: string;
  sourceStatus?: 'live' | 'demo' | 'unavailable';
  asOf?: string;
  fallback?: boolean;
  engine?: string;
  runId?: string;
  modelId?: string;
  confidence?: 'High' | 'Medium' | 'Low';
  abstained?: boolean;
  claims?: Array<{
    text: string;
    evidence: string[];
    numbers?: Array<{ value: any; evidence: string }>;
  }>;
  gaps?: string[];
  followUps?: string[];
  evidencePack?: Record<string, any>;
  timings?: {
    total_ms?: number;
    total_latency_ms?: number;
    tools_executed?: string[];
  };
  toolCalls?: Array<{ tool: string; args: any }>;
}

const ThumbUpIcon: React.FC = () => (
  <svg className="w-3.5 h-3.5 fill-current inline-block" viewBox="0 0 24 24" aria-hidden="true">
    <path d="M2 20h2c.55 0 1-.45 1-1v-9c0-.55-.45-1-1-1H2v11zm19.83-7.12c.11-.25.17-.52.17-.8V11c0-1.1-.9-2-2-2h-5.5l.92-4.65c.05-.22.02-.46-.08-.66-.23-.45-.52-.86-.88-1.22L14 2 7.59 8.41C7.22 8.79 7 9.3 7 9.83v7.84C7 18.95 8.05 20 9.35 20h7.62c.83 0 1.54-.5 1.84-1.22l3.02-7.05v-.85z" />
  </svg>
);

const ThumbDownIcon: React.FC = () => (
  <svg className="w-3.5 h-3.5 fill-current inline-block" viewBox="0 0 24 24" aria-hidden="true">
    <path d="M22 4h-2c-.55 0-1 .45-1 1v9c0 .55.45 1 1 1h2V4zM2.17 11.12c-.11.25-.17.52-.17.8V13c0 1.1.9 2 2 2h5.5l-.92 4.65c-.05.22-.02.46.08.66.23.45.52.86.88 1.22L10 22l6.41-6.41c.37-.38.59-.89.59-1.42V6.33C17 5.05 15.95 4 14.65 4H7.03c-.83 0-1.54.5-1.84 1.22l-3.02 7.05v.85z" />
  </svg>
);

const parseMarkupAttributes = (attrStr: string): Record<string, any> => {
  const attrs: Record<string, any> = {};
  let i = 0;
  const n = attrStr.length;

  const coerceVal = (rawVal: string): any => {
    let clean = rawVal;
    if (clean.includes('&quot;')) {
      clean = clean.replace(/&quot;/g, '"');
    }
    if (clean === 'true') return true;
    if (clean === 'false') return false;
    if (clean.trim() !== '' && !isNaN(Number(clean))) return Number(clean);
    const trimmed = clean.trim();
    if ((trimmed.startsWith('[') && trimmed.endsWith(']')) || (trimmed.startsWith('{') && trimmed.endsWith('}'))) {
      try {
        return JSON.parse(trimmed);
      } catch {
        return clean;
      }
    }
    return clean;
  };

  while (i < n) {
    while (i < n && /\s/.test(attrStr[i])) i++;
    if (i >= n) break;
    const keyMatch = /^([a-zA-Z0-9_]+)=/.exec(attrStr.slice(i));
    if (!keyMatch) {
      i++;
      continue;
    }
    const key = keyMatch[1];
    i += keyMatch[0].length;
    if (i >= n) break;

    const ch = attrStr[i];
    if (ch === '"' || ch === "'") {
      const quote = ch;
      i++;
      const start = i;
      while (i < n && attrStr[i] !== quote) {
        if (attrStr[i] === '\\' && i + 1 < n) i++;
        i++;
      }
      attrs[key] = coerceVal(attrStr.slice(start, i));
      if (i < n) i++;
    } else if (ch === '{') {
      i++;
      const start = i;
      let depth = 1;
      let inStr: string | null = null;
      while (i < n && depth > 0) {
        const c = attrStr[i];
        if (inStr) {
          if (c === '\\' && i + 1 < n) i++;
          else if (c === inStr) inStr = null;
        } else {
          if (c === '"' || c === "'") inStr = c;
          else if (c === '{') depth++;
          else if (c === '}') depth--;
        }
        i++;
      }
      const rawInner = attrStr.slice(start, depth === 0 ? i - 1 : i);
      attrs[key] = coerceVal(rawInner);
    } else {
      const start = i;
      while (i < n && !/\s/.test(attrStr[i])) i++;
      attrs[key] = coerceVal(attrStr.slice(start, i));
    }
  }
  return attrs;
};

const renderFormattedInlineText = (
  str: string,
  onCiteClick?: (evId: string) => void
): React.ReactNode => {
  // Matches bold (**bold**) or citation chips ([E1], [E2], etc.)
  const parts = str.split(/(\*\*.*?\*\*|\[E\d+\])/g);
  return parts.map((part, pIdx) => {
    if (part.startsWith('**') && part.endsWith('**')) {
      return (
        <strong key={pIdx} className="font-semibold text-slate-900">
          {part.slice(2, -2)}
        </strong>
      );
    }
    const citeMatch = /^\[(E\d+)\]$/.exec(part);
    if (citeMatch) {
      const evId = citeMatch[1];
      return (
        <button
          key={pIdx}
          type="button"
          onClick={() => onCiteClick && onCiteClick(evId)}
          className="inline-flex items-center px-1.5 py-0.2 mx-0.5 rounded text-[10px] font-mono font-bold bg-amber-100 text-amber-900 border border-amber-300 hover:bg-amber-200 transition-colors cursor-pointer"
          title={`View evidence [${evId}]`}
          aria-label={`View evidence ${evId}`}
        >
          [{evId}]
        </button>
      );
    }
    return part;
  });
};

export const CopilotDrawer: React.FC = () => {
  const { authToken, userRole, currentUser, copilotOpen, setCopilotOpen } = useDashboardStore();
  const isOpen = copilotOpen;
  const setIsOpen = setCopilotOpen;

  const [inputQuery, setInputQuery] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isExpanded, setIsExpanded] = useState(false);
  const [expandedEvidenceIds, setExpandedEvidenceIds] = useState<Record<string, boolean>>({});
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([
    {
      id: 'welcome-1',
      role: 'assistant',
      content:
        '# DGIPR Nirdeshak (निर्देशाक)\n\nWelcome Officer. Ask questions in **Marathi (मराठी)**, **Hindi (हिंदी)**, or **English** to inspect role-scoped governance metrics across Maharashtra.',
      sourceStatus: 'live',
      asOf: new Date().toISOString(),
    },
  ]);

  // "Explain this number" and Data Provenance state
  const [explainedTool, setExplainedTool] = useState<{
    tool: string;
    data: any;
    sourceUrl?: string;
    sourceStatus?: string;
    asOf?: string;
  } | null>(null);

  const handleEvidenceClick = (evOrId: string | any, msg?: Message) => {
    let evItem: any = null;
    let id = '';

    if (typeof evOrId === 'string') {
      id = evOrId;
      evItem = msg?.evidencePack?.items?.find((it: any) => it.id === id);
    } else if (evOrId && typeof evOrId === 'object') {
      id = evOrId.id || 'Evidence';
      evItem = evOrId;
    }

    setExplainedTool({
      tool: `Evidence [${id}] · ${evItem?.source_table || 'Grounded DGIPR Record'}`,
      data: evItem?.data || evItem || { evidence_id: id },
      sourceUrl: evItem?.source_url,
      sourceStatus: evItem?.source_status || msg?.sourceStatus || 'live',
      asOf: evItem?.as_of || msg?.asOf,
    });
  };

  // Officer preferences & "What I remember about you"
  const [preferences, setPreferences] = useState<Array<{ id: string; memory: string }>>([]);
  const [showPreferences, setShowPreferences] = useState(false);

  // Thumbs feedback state
  const [feedbackGiven, setFeedbackGiven] = useState<Record<string, 'up' | 'down'>>({});

  const messagesEndRef = useRef<HTMLDivElement>(null);

  // Auto-scroll to bottom of chat
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, statusMessage]);

  const getEffectiveToken = () => {
    if (authToken) return authToken;
    if (typeof window !== 'undefined') {
      return localStorage.getItem('maha_auth_token') || localStorage.getItem('token') || '';
    }
    return '';
  };

  // Fetch officer memories on drawer open
  useEffect(() => {
    if (isOpen) {
      fetchMemories();
    }
  }, [isOpen]);

  const fetchMemories = async () => {
    try {
      const token = getEffectiveToken();
      const res = await fetch('/api/v1/copilot/memory', {
        credentials: 'same-origin',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (res.ok) {
        const data = await res.json();
        setPreferences(data.preferences || []);
      }
    } catch {
      // Memory failure is fail-open
    }
  };

  const handleForgetMe = async () => {
    try {
      const token = getEffectiveToken();
      const res = await fetch('/api/v1/copilot/memory', {
        method: 'DELETE',
        credentials: 'same-origin',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (res.ok) {
        setPreferences([]);
      }
    } catch {
      // Fail-open
    }
  };

  const handleSendQuery = async (queryText?: string) => {
    const q = (queryText || inputQuery).trim();
    if (!q || isLoading) return;

    setInputQuery('');
    const userMsgId = `user-${Date.now()}`;
    const assistantMsgId = `assistant-${Date.now()}`;

    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: 'user', content: q },
      { id: assistantMsgId, role: 'assistant', content: '', toolCalls: [] },
    ]);

    setIsLoading(true);
    setStatusMessage('Consulting DGIPR analytical data services...');

    try {
      const token = getEffectiveToken();
      const response = await fetch('/api/v1/copilot/query', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ query: q }),
      });

      if (!response.ok) {
        throw new Error(`Copilot query failed (HTTP ${response.status})`);
      }

      const reader = response.body?.getReader();
      if (!reader) throw new Error('No readable stream available');

      const decoder = new TextDecoder();
      let buffer = '';
      let eventType = 'message';

      const processSseLine = (rawLine: string) => {
        const line = rawLine.replace(/\r$/, '');
        if (line === '') {
          eventType = 'message';
          return;
        }
        if (line.startsWith('event:')) {
          eventType = line.slice(6).trim() || 'message';
          return;
        }
        if (!line.startsWith('data:')) {
          return;
        }
        const dataStr = line.slice(5).trim();
        if (!dataStr) return;

        try {
          const payload = JSON.parse(dataStr);

          if (eventType === 'status') {
            setStatusMessage(payload.message || 'Processing...');
            if (payload.step === 'tool_call') {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? {
                        ...m,
                        toolCalls: [...(m.toolCalls || []), { tool: payload.tool, args: payload.args }],
                      }
                    : m
                )
              );
            }
          } else if (eventType === 'chunk') {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, content: payload.replace ? payload.text : m.content + payload.text } : m
              )
            );
          } else if (eventType === 'done') {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      runId: payload.run_id,
                      sourceStatus: payload.source_status || 'live',
                      asOf: payload.as_of,
                      fallback: payload.fallback,
                      engine: payload.engine,
                      modelId: payload.model_id,
                      viewSpec: payload.view_spec,
                      confidence: payload.confidence,
                      abstained: payload.abstained,
                      claims: payload.claims,
                      gaps: payload.gaps,
                      followUps: payload.follow_ups,
                      evidencePack: payload.evidence_pack,
                      timings: payload.timings,
                    }
                  : m
              )
            );
            setStatusMessage(null);
          }
        } catch {
          // Ignore partial or non-JSON lines in stream
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          buffer += decoder.decode();
          if (buffer.trim()) {
            for (const tailLine of buffer.split('\n')) {
              processSseLine(tailLine);
            }
          }
          break;
        }

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          processSseLine(line);
        }
      }
    } catch (err: any) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId
            ? {
                ...m,
                content:
                  '<Callout type="warning" message="Service communication interrupted. Displaying unverified offline/demo fallback data." />\n\n<KpiCard title="Statewide Governance" value="88.4" unit="%" status="positive" caption="Composite Baseline" />\n\n<KpiCard title="Total Districts" value="36" unit="Districts" status="positive" caption="All Districts Reporting" />',
                sourceStatus: 'demo',
                fallback: true,
                viewSpec: {
                  version: '1.0',
                  title: 'Statewide Resilience Summary',
                  components: [
                    {
                      component: 'Callout',
                      type: 'warning',
                      message: 'Service communication interrupted. Displaying unverified offline/demo fallback data.',
                    },
                    {
                      component: 'KpiCard',
                      title: 'Statewide Governance',
                      value: '88.4',
                      unit: '%',
                      status: 'positive',
                      caption: 'Composite Baseline',
                    },
                    {
                      component: 'KpiCard',
                      title: 'Total Districts',
                      value: '36',
                      unit: 'Districts',
                      status: 'positive',
                      caption: 'All Districts Reporting',
                    },
                  ],
                },
              }
            : m
        )
      );
      setStatusMessage(null);
    } finally {
      setIsLoading(false);
      fetchMemories();
    }
  };

  const handleFeedback = async (runId: string | undefined, rating: 'up' | 'down') => {
    if (!runId) return;
    setFeedbackGiven((prev) => ({ ...prev, [runId]: rating }));
    try {
      const token = getEffectiveToken();
      await fetch('/api/v1/copilot/feedback', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          run_id: runId,
          rating: rating === 'up' ? 'thumbs_up' : 'thumbs_down',
        }),
      });
    } catch {
      // Fail-open
    }
  };

  // Render OpenUI ViewSpec or Fallback Markup Parser
  const renderFallbackMarkupOrText = (text: string, msg?: Message) => {
    if (!text) return null;

    const onCite = (evId: string) => handleEvidenceClick(evId, msg);

    const tagPattern = /<([A-Z][a-zA-Z0-9]+)((?:\s+(?:[^>"']|"[^"]*"|'[^']*')*)?)(?:\/>|>([\s\S]*?)<\/\1>)/g;

    if (tagPattern.test(text)) {
      tagPattern.lastIndex = 0;
      const elements: React.ReactNode[] = [];
      let lastIndex = 0;
      let match: RegExpExecArray | null;
      let idx = 0;

      while ((match = tagPattern.exec(text)) !== null) {
        const preceding = text.slice(lastIndex, match.index).trim();
        if (preceding) {
          elements.push(
            <div key={`txt-${idx++}`} className="text-xs text-slate-700 leading-relaxed my-1">
              {renderFormattedInlineText(preceding, onCite)}
            </div>
          );
        }
        const tag = match[1];
        const attrStr = match[2] || '';
        const childrenText = match[3] || '';
        const attrs = parseMarkupAttributes(attrStr);
        const renderedChildren = childrenText.trim()
          ? renderFallbackMarkupOrText(childrenText, msg)
          : null;

        if (tag === 'Callout') {
          elements.push(
            <Callout key={`tag-${idx++}`} type={attrs.type || 'info'} message={attrs.message || childrenText} />
          );
        } else if (tag === 'Heading') {
          elements.push(
            <Heading key={`tag-${idx++}`} level={Number(attrs.level) || 2} text={attrs.text || childrenText} />
          );
        } else if (tag === 'Text') {
          elements.push(
            <Text key={`tag-${idx++}`} content={attrs.content || childrenText} />
          );
        } else if (tag === 'KpiCard' || tag === 'Stat') {
          elements.push(
            <KpiCard
              key={`tag-${idx++}`}
              title={attrs.title || attrs.label || ''}
              value={attrs.value ?? ''}
              unit={attrs.unit}
              delta={attrs.delta}
              status={attrs.status}
              caption={attrs.caption}
              onExplain={() => setExplainedTool({ tool: tag, data: attrs })}
            />
          );
        } else if (tag === 'Card') {
          elements.push(
            <div key={`tag-${idx++}`} className="p-3.5 rounded-xl border border-slate-200 bg-white shadow-sm space-y-2">
              {attrs.title && (
                <div className="text-xs font-bold text-slate-800 border-b border-slate-100 pb-1.5">
                  {attrs.title}
                </div>
              )}
              {renderedChildren}
            </div>
          );
        } else if (tag === 'Stack') {
          elements.push(
            <Stack key={`tag-${idx++}`} direction={attrs.direction === 'horizontal' ? 'horizontal' : 'vertical'}>
              {renderedChildren}
            </Stack>
          );
        } else if (tag === 'PieChart') {
          elements.push(
            <PieChart
              key={`tag-${idx++}`}
              title={attrs.title || 'Distribution Overview'}
              categories={attrs.categories}
              values={attrs.values}
              variant={attrs.variant || 'donut'}
              data={attrs.data}
              onExplain={() => setExplainedTool({ tool: 'PieChart', data: attrs })}
            >
              {renderedChildren}
            </PieChart>
          );
        } else if (tag === 'BarChart') {
          elements.push(
            <BarChart
              key={`tag-${idx++}`}
              title={attrs.title || 'Comparison Chart'}
              xKey={attrs.xKey || attrs.x_key || 'x'}
              yKey={attrs.yKey || attrs.y_key || 'y'}
              categories={attrs.categories}
              values={attrs.values}
              series={attrs.series}
              data={attrs.data}
              onExplain={() => setExplainedTool({ tool: 'BarChart', data: attrs })}
            >
              {renderedChildren}
            </BarChart>
          );
        } else if (tag === 'LineChart') {
          elements.push(
            <LineChart
              key={`tag-${idx++}`}
              title={attrs.title || 'Trend Trajectory'}
              xKey={attrs.xKey || attrs.x_key || 'day'}
              yKey={attrs.yKey || attrs.y_key || 'value'}
              categories={attrs.categories}
              values={attrs.values}
              series={attrs.series}
              data={attrs.data}
              onExplain={() => setExplainedTool({ tool: 'LineChart', data: attrs })}
            >
              {renderedChildren}
            </LineChart>
          );
        } else if (tag === 'GraphView') {
          elements.push(
            <GraphView
              key={`tag-${idx++}`}
              title={attrs.title || 'Graph Relationship View'}
              nodes={attrs.nodes || []}
              edges={attrs.edges || []}
            >
              {renderedChildren}
            </GraphView>
          );
        } else if (tag === 'DataTable') {
          elements.push(
            <DataTable
              key={`tag-${idx++}`}
              columns={attrs.columns || []}
              rows={attrs.rows || []}
              caption={attrs.caption || attrs.title}
            />
          );
        } else {
          elements.push(
            <div key={`tag-${idx++}`} className="text-xs text-slate-600 bg-slate-100 p-2 rounded">
              {renderedChildren || match[0]}
            </div>
          );
        }
        lastIndex = tagPattern.lastIndex;
      }

      const trailing = text.slice(lastIndex).trim();
      if (trailing) {
        elements.push(
          <div key={`txt-${idx++}`} className="text-xs text-slate-700 leading-relaxed my-1">
            {renderFormattedInlineText(trailing, onCite)}
          </div>
        );
      }
      return <div className="space-y-2">{elements}</div>;
    }

    const lines = text.split('\n');
    return (
      <div className="space-y-1.5 font-sans text-xs leading-relaxed text-slate-800">
        {lines.map((line, lIdx) => {
          const trimmed = line.trim();
          if (!trimmed) return <div key={lIdx} className="h-1.5" />;
          if (trimmed.startsWith('# ')) {
            return <Heading key={lIdx} level={1} text={trimmed.replace(/^#\s+/, '')} />;
          }
          if (trimmed.startsWith('## ')) {
            return <Heading key={lIdx} level={2} text={trimmed.replace(/^##\s+/, '')} />;
          }
          if (trimmed.startsWith('### ')) {
            return <Heading key={lIdx} level={3} text={trimmed.replace(/^###\s+/, '')} />;
          }
          if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
            return (
              <li key={lIdx} className="ml-4 list-disc text-slate-700">
                {renderFormattedInlineText(trimmed.replace(/^[-*]\s+/, ''), onCite)}
              </li>
            );
          }
          return <p key={lIdx} className="my-0.5">{renderFormattedInlineText(line, onCite)}</p>;
        })}
      </div>
    );
  };

  const renderViewSpecComponent = (c: any, idx: number): React.ReactNode => {
    if (!c || !c.component) return null;
    if (c.component === 'Heading') return <Heading key={idx} level={c.level} text={c.text} />;
    if (c.component === 'Text') return <Text key={idx} content={c.content} />;
    if (c.component === 'Callout') return <Callout key={idx} type={c.type} message={c.message} />;
    if (c.component === 'KpiCard' || c.component === 'Stat') {
      return (
        <KpiCard
          key={idx}
          title={c.title || c.label || ''}
          value={c.value ?? ''}
          unit={c.unit}
          delta={c.delta}
          status={c.status}
          caption={c.caption}
          onExplain={() => setExplainedTool({ tool: c.component, data: c })}
        />
      );
    }
    if (c.component === 'DataTable') {
      return <DataTable key={idx} columns={c.columns} rows={c.rows} caption={c.caption} />;
    }
    if (c.component === 'PieChart') {
      return (
        <PieChart
          key={idx}
          title={c.title}
          categories={c.categories}
          values={c.values}
          variant={c.variant || 'donut'}
          data={c.data}
          onExplain={() => setExplainedTool({ tool: 'PieChart', data: c.data || c.values })}
        >
          {c.text_summary && <Text content={c.text_summary} />}
        </PieChart>
      );
    }
    if (c.component === 'BarChart') {
      return (
        <BarChart
          key={idx}
          title={c.title}
          xKey={c.x_key || c.xKey}
          yKey={c.y_key || c.yKey}
          categories={c.categories}
          values={c.values}
          series={c.series}
          data={c.data}
          onExplain={() => setExplainedTool({ tool: 'BarChart', data: c.data })}
        >
          {c.text_summary && <Text content={c.text_summary} />}
        </BarChart>
      );
    }
    if (c.component === 'LineChart') {
      return (
        <LineChart
          key={idx}
          title={c.title}
          xKey={c.x_key || c.xKey}
          yKey={c.y_key || c.yKey}
          categories={c.categories}
          values={c.values}
          series={c.series}
          data={c.data}
          onExplain={() => setExplainedTool({ tool: 'LineChart', data: c.data })}
        >
          {c.text_summary && <Text content={c.text_summary} />}
        </LineChart>
      );
    }
    if (c.component === 'GraphView') {
      return (
        <GraphView key={idx} title={c.title} nodes={c.nodes} edges={c.edges}>
          {c.text_summary && <Text content={c.text_summary} />}
        </GraphView>
      );
    }
    if (c.component === 'Stack') {
      return (
        <Stack key={idx} direction={c.direction}>
          {c.children?.map((sub: any, sIdx: number) => renderViewSpecComponent(sub, sIdx))}
        </Stack>
      );
    }
    return null;
  };

  // Render OpenUI ViewSpec or Markdown fallback
  const renderMessageContent = (msg: Message) => {
    if (msg.role === 'user') {
      return (
        <div className="bg-amber-600 text-white font-medium text-xs px-3.5 py-2.5 rounded-2xl rounded-tr-none shadow-sm max-w-[85%] self-end">
          {msg.content}
        </div>
      );
    }

    // Assistant response
    return (
      <div className="bg-white border border-slate-200 text-slate-800 text-xs p-4 rounded-2xl rounded-tl-none shadow-sm w-full space-y-3">
        {/* Source and Status Badges */}
        <div className="flex items-center justify-between border-b border-slate-100 pb-2">
          <div className="flex items-center gap-2">
            <span
              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider ${
                msg.sourceStatus === 'live'
                  ? 'bg-emerald-100 text-emerald-800'
                  : 'bg-amber-100 text-amber-800'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  msg.sourceStatus === 'live' ? 'bg-emerald-600' : 'bg-amber-600'
                }`}
              />
              {msg.sourceStatus || 'LIVE'} DATA
            </span>
            {msg.fallback && (
              <span className="bg-slate-100 text-slate-600 px-1.5 py-0.5 rounded text-[10px] font-semibold">
                Deterministic OpenUI
              </span>
            )}
            {msg.engine === 'c1' && (
              <span className="bg-purple-100 text-purple-800 border border-purple-200 px-1.5 py-0.5 rounded text-[10px] font-semibold">
                Thesys C1 UI
              </span>
            )}
          </div>
          {msg.asOf && (
            <span className="text-[10px] text-slate-400 font-mono">
              as of {new Date(msg.asOf).toLocaleTimeString()}
            </span>
          )}
        </div>

        {/* Explicit Fallback Warning Banner when running without live FastAPI telemetry */}
        {(msg.fallback || (msg.sourceStatus && msg.sourceStatus !== 'live')) && (
          <div
            role="alert"
            className="rounded-lg border border-amber-300 bg-amber-50/90 px-3 py-2 text-[11px] text-amber-950 flex items-center gap-2"
          >
            <MaterialIcon name="warning" size="xs" className="text-amber-700 shrink-0" />
            <span>
              {msg.sourceStatus === 'unavailable'
                ? 'Nirdeshak Copilot is disabled or forbidden on the connected FastAPI backend (HTTP 403). Live Copilot responses are unavailable.'
                : 'Backend telemetry offline or unreachable. Displaying unverified fallback/demo data — not live FastAPI backend records.'}
            </span>
          </div>
        )}

        {/* ViewSpec Render if available, plus verified evidence claims; else OpenUI Lang markup parser */}
        {(msg.viewSpec && msg.viewSpec.components) ? (
          <div className="space-y-3">
            {msg.claims && msg.claims.length > 0 && !msg.abstained && (
              <div className="rounded-lg border border-blue-200/80 bg-blue-50/50 p-3 space-y-1 text-xs text-slate-800">
                <div className="text-[11px] font-bold text-blue-900">Verified Governance Findings</div>
                <ul className="list-disc list-inside space-y-1">
                  {msg.claims.slice(0, 6).map((cl, cIdx) => {
                    const hasInlineCite = /\[E\d+\]/.test(cl.text || '');
                    const citeSuffix = !hasInlineCite && cl.evidence?.length ? ` ${cl.evidence.map((e) => `[${e}]`).join(' ')}` : '';
                    return (
                      <li key={cIdx} className="leading-relaxed">
                        {renderFormattedInlineText(`${cl.text || ''}${citeSuffix}`, (evId) => handleEvidenceClick(evId, msg))}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
            {msg.viewSpec.components.map((c: any, idx: number) => renderViewSpecComponent(c, idx))}
          </div>
        ) : (
          renderFallbackMarkupOrText(msg.content, msg)
        )}

        {/* "What I could not find" List (Gaps) */}
        {msg.gaps && msg.gaps.length > 0 && (
          <div className="bg-amber-50/70 border border-amber-200/80 rounded-xl p-3 space-y-1.5 text-xs">
            <div className="flex items-center gap-1.5 font-bold text-amber-900 text-[11px]">
              <MaterialIcon name="help_outline" size="xs" className="text-amber-700" />
              What I could not find:
            </div>
            <ul className="list-disc list-inside space-y-0.5 text-[11px] text-amber-950">
              {msg.gaps.map((gap, gIdx) => (
                <li key={gIdx} className="leading-relaxed">{gap}</li>
              ))}
            </ul>
          </div>
        )}

        {/* "How I answered" Panel */}
        {(msg.evidencePack || (msg.toolCalls && msg.toolCalls.length > 0) || msg.modelId) && (
          <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 space-y-2 text-xs">
            <div className="flex items-center justify-between font-semibold text-slate-800">
              <span className="flex items-center gap-1.5 text-[11px] text-slate-700">
                <MaterialIcon name="info" size="xs" className="text-amber-600" />
                How I answered:
              </span>
              {msg.confidence && (
                <span
                  className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider ${
                    msg.confidence === 'High'
                      ? 'bg-emerald-100 text-emerald-800 border border-emerald-200'
                      : msg.confidence === 'Medium'
                      ? 'bg-amber-100 text-amber-800 border border-amber-200'
                      : 'bg-rose-100 text-rose-800 border border-rose-200'
                  }`}
                >
                  {msg.confidence} Confidence
                </span>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2 text-[11px] text-slate-600 pt-1 border-t border-slate-200/60">
              <div>
                <span className="text-slate-400 font-medium">Model: </span>
                <span className="font-mono text-slate-800">{msg.modelId?.replace('models/', '') || 'gemma-4-26b'}</span>
              </div>
              <div>
                <span className="text-slate-400 font-medium">Timings: </span>
                <span className="font-mono text-slate-800">
                  {(() => {
                    const ms = msg.timings?.total_ms ?? msg.timings?.total_latency_ms;
                    if (!ms) return '< 1s';
                    return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`;
                  })()}
                </span>
              </div>
            </div>

            {/* Tools Called */}
            {((msg.timings?.tools_executed && msg.timings.tools_executed.length > 0) || (msg.toolCalls && msg.toolCalls.length > 0)) && (
              <div className="text-[11px]">
                <span className="text-slate-400 font-medium">Tools Called: </span>
                <div className="flex flex-wrap gap-1 mt-1">
                  {Array.from(new Set([
                    ...(msg.timings?.tools_executed || []),
                    ...(msg.toolCalls?.map((t) => t.tool) || [])
                  ])).map((tName, tIdx) => (
                    <span key={tIdx} className="bg-white border border-slate-200 px-1.5 py-0.5 rounded text-[10px] font-mono text-slate-700">
                      {tName}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {/* Evidence IDs (Cited first, collapsible when large) */}
            {msg.evidencePack?.items && msg.evidencePack.items.length > 0 && (() => {
              const allItems: any[] = msg.evidencePack.items;
              const citedSet = new Set<string>();
              (msg.claims || []).forEach((cl) => (cl.evidence || []).forEach((id) => citedSet.add(id)));
              const citedItems = citedSet.size > 0 ? allItems.filter((ev) => citedSet.has(ev.id)) : allItems.slice(0, 8);
              const showAll = !!expandedEvidenceIds[msg.id];
              const displayedItems = showAll ? allItems : citedItems.slice(0, 10);
              return (
                <div className="text-[11px]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-slate-400 font-medium">
                      Evidence Grounding ({citedItems.length} cited of {allItems.length}):
                    </span>
                    {allItems.length > displayedItems.length || showAll ? (
                      <button
                        type="button"
                        onClick={() => setExpandedEvidenceIds((prev) => ({ ...prev, [msg.id]: !showAll }))}
                        className="text-[10px] font-semibold text-amber-700 hover:text-amber-900 cursor-pointer"
                      >
                        {showAll ? 'Show cited only' : `Show all ${allItems.length}`}
                      </button>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-1 mt-1">
                    {displayedItems.map((ev: any) => (
                      <button
                        key={ev.id}
                        type="button"
                        onClick={() => handleEvidenceClick(ev, msg)}
                        className="inline-flex items-center gap-1 bg-amber-50 border border-amber-300 hover:bg-amber-100 text-amber-900 px-1.5 py-0.5 rounded text-[10px] font-mono font-bold cursor-pointer transition-colors"
                        title={`Inspect ${ev.source_table} [${ev.id}]`}
                      >
                        <span>[{ev.id}]</span>
                        <span className="text-slate-500 font-normal">{ev.source_table}</span>
                      </button>
                    ))}
                  </div>
                </div>
              );
            })()}
          </div>
        )}

        {/* Suggested Follow-up Questions */}
        {msg.followUps && msg.followUps.length > 0 && (
          <div className="flex flex-wrap gap-1.5 pt-1">
            {msg.followUps.map((fu, fIdx) => (
              <button
                key={fIdx}
                onClick={() => handleSendQuery(fu)}
                className="text-[11px] bg-slate-100 hover:bg-amber-50 hover:text-amber-900 hover:border-amber-300 text-slate-700 border border-slate-200 px-2.5 py-1 rounded-full transition-colors cursor-pointer text-left"
              >
                💡 {fu}
              </button>
            ))}
          </div>
        )}

        {/* Footer Actions: Thumbs Feedback & Tool Audits */}
        <div className="flex items-center justify-between border-t border-slate-100 pt-2 text-[11px] text-slate-500">
          <div className="flex items-center gap-1">
            <span>Was this helpful?</span>
            <button
              onClick={() => handleFeedback(msg.runId, 'up')}
              className={`p-1 rounded hover:bg-slate-100 ${
                feedbackGiven[msg.runId || ''] === 'up' ? 'text-emerald-600 font-bold' : 'text-slate-400'
              }`}
              title="Thumbs Up"
              aria-label="Thumbs Up"
            >
              <ThumbUpIcon />
            </button>
            <button
              onClick={() => handleFeedback(msg.runId, 'down')}
              className={`p-1 rounded hover:bg-slate-100 ${
                feedbackGiven[msg.runId || ''] === 'down' ? 'text-rose-600 font-bold' : 'text-slate-400'
              }`}
              title="Thumbs Down"
              aria-label="Thumbs Down"
            >
              <ThumbDownIcon />
            </button>
          </div>

          <div className="flex items-center gap-2">
            {msg.evidencePack?.items && msg.evidencePack.items.length > 0 && (
              <button
                onClick={() => setExplainedTool({ tool: 'Evidence Pack', data: msg.evidencePack })}
                className="text-amber-700 hover:text-amber-900 font-medium flex items-center gap-1 cursor-pointer"
              >
                <MaterialIcon name="fact_check" size="xs" />
                <span>Evidence Pack ({msg.evidencePack.items.length})</span>
              </button>
            )}
            {msg.toolCalls && msg.toolCalls.length > 0 && (
              <button
                onClick={() => setExplainedTool({ tool: msg.toolCalls![0].tool, data: msg.toolCalls![0].args })}
                className="text-amber-700 hover:text-amber-900 font-medium flex items-center gap-1 cursor-pointer"
              >
                <MaterialIcon name="visibility" size="xs" />
                <span>Inspect Query</span>
              </button>
            )}
          </div>
        </div>
      </div>
    );
  };

  return (
    <>
      {/* Docked Edge Trigger Button in HUD (Never overlaps dashboard cards or bottom telemetry) */}
      <button
        onClick={() => setIsOpen(true)}
        className="fixed right-0 top-1/2 -translate-y-1/2 z-40 bg-gradient-to-l from-amber-600 to-amber-700 hover:from-amber-500 hover:to-amber-600 text-white py-2 px-1.5 rounded-l-lg shadow-xl hover:pl-2.5 transition-all flex flex-col items-center gap-1 cursor-pointer focus:outline-none focus:ring-2 focus:ring-amber-300 group"
        aria-label="Open DGIPR Nirdeshak"
        title="DGIPR Nirdeshak"
      >
        <MaterialIcon name="auto_awesome" size="xs" />
        <span className="text-[10px] font-bold tracking-wider [writing-mode:vertical-rl] rotate-180 uppercase hidden sm:inline">
          Nirdeshak
        </span>
      </button>

      {/* Slide-out Copilot Drawer */}
      {isOpen && (
        <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/30 backdrop-blur-[2px] transition-all">
          <div
            className={`w-full ${isExpanded ? 'max-w-3xl' : 'max-w-lg'} bg-slate-50 h-full shadow-2xl flex flex-col border-l border-slate-200 animate-in slide-in-from-right duration-300 transition-[max-width]`}
            role="dialog"
            aria-label="DGIPR Open UI Copilot Interface"
          >
            {/* Header */}
            <div className="bg-slate-900 text-white p-4 flex items-center justify-between border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-lg bg-amber-500/20 border border-amber-500/40 flex items-center justify-center text-amber-400">
                  <MaterialIcon name="auto_awesome" size="sm" />
                </div>
                <div>
                  <h3 className="text-xs font-bold tracking-tight text-white flex items-center gap-2">
                    <span>DGIPR Nirdeshak (निर्देशाक)</span>
                    <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-amber-500/20 text-amber-300 border border-amber-500/30">
                      {messages.slice().reverse().find((m) => m.modelId)?.modelId?.replace('models/', '') || 'gemma-4-26b'}
                    </span>
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Governed Read-Only Intelligence • User: {currentUser?.name || 'Officer'}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setIsExpanded(!isExpanded)}
                  className="p-1.5 rounded-md hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
                  title={isExpanded ? 'Collapse Drawer Width' : 'Expand Drawer Width'}
                  aria-label={isExpanded ? 'Collapse Drawer Width' : 'Expand Drawer Width'}
                >
                  <svg className="w-4 h-4 fill-current" viewBox="0 0 24 24" aria-hidden="true">
                    {isExpanded ? (
                      <path d="M5 16h3v3h2v-5H5v2zm3-8H5v2h5V5H8v3zm6 11h2v-3h3v-2h-5v5zm2-11V5h-2v5h5V8h-3z" />
                    ) : (
                      <path d="M7 14H5v5h5v-2H7v-3zm-2-4h2V7h3V5H5v5zm12 7h-3v2h5v-5h-2v3zM14 5v2h3v3h2V5h-5z" />
                    )}
                  </svg>
                </button>
                <button
                  onClick={() => setShowPreferences(!showPreferences)}
                  className="p-1.5 rounded-md hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
                  title="What I remember about you"
                  aria-label="View user memories"
                >
                  <MaterialIcon name="history" size="sm" />
                </button>
                <button
                  onClick={() => setIsOpen(false)}
                  className="p-1.5 rounded-md hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
                  aria-label="Close Nirdeshak"
                >
                  <MaterialIcon name="close" size="sm" />
                </button>
              </div>
            </div>

            {/* "What I remember about you" Collapsible Panel */}
            {showPreferences && (
              <div className="bg-amber-50/80 border-b border-amber-200 p-3.5 text-xs text-amber-950 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-bold flex items-center gap-1.5">
                    <MaterialIcon name="history" size="xs" className="text-amber-700" />
                    What I Remember About You (Mem0 Preferences):
                  </span>
                  <button
                    onClick={handleForgetMe}
                    className="text-[11px] font-semibold text-rose-700 hover:underline flex items-center gap-1"
                  >
                    <MaterialIcon name="close" size="xs" /> Forget Me
                  </button>
                </div>
                {preferences.length > 0 ? (
                  <ul className="list-disc list-inside space-y-1 text-[11px] text-slate-700">
                    {preferences.map((p) => (
                      <li key={p.id}>{p.memory}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-[11px] text-slate-500 italic">
                    No presentation preferences stored yet. Preferences are extracted only for language and formatting choices.
                  </p>
                )}
              </div>
            )}

            {/* Chat Messages Body */}
            <div className="flex-1 overflow-y-auto p-4 space-y-4 flex flex-col">
              {messages.map((m) => (
                <React.Fragment key={m.id}>{renderMessageContent(m)}</React.Fragment>
              ))}

              {/* Live Status Pipeline Indicator */}
              {statusMessage && (
                <div className="p-3 rounded-xl bg-amber-50/80 border border-amber-200 text-amber-900 text-xs flex items-center gap-2 animate-pulse">
                  <MaterialIcon name="sync" size="xs" spin className="text-amber-700" />
                  <span>{statusMessage}</span>
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>

            {/* Quick Action Suggestion Chips */}
            <div className="px-4 py-2 border-t border-slate-200 bg-white flex gap-2 overflow-x-auto text-[11px]">
              <button
                onClick={() => handleSendQuery('महाराष्ट्र राज्य क्रमवारी दाखवा (Show Leaderboard)')}
                className="whitespace-nowrap px-2.5 py-1 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 text-slate-700 transition-colors"
              >
                राज्य क्रमवारी (Leaderboard)
              </button>
              <button
                onClick={() => handleSendQuery('पालघर जिल्ह्याचा स्कोअर ब्रेकडाऊन (Palghar Profile)')}
                className="whitespace-nowrap px-2.5 py-1 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 text-slate-700 transition-colors"
              >
                पालघर ब्रेकडाऊन
              </button>
              <button
                onClick={() => handleSendQuery('Active 90-minute SLA crisis tickets and rumors')}
                className="whitespace-nowrap px-2.5 py-1 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 text-slate-700 transition-colors"
              >
                Crisis SLA Rumors
              </button>
            </div>

            {/* Input Box */}
            <div className="p-3 bg-white border-t border-slate-200 flex items-center gap-2">
              <input
                type="text"
                value={inputQuery}
                onChange={(e) => setInputQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleSendQuery()}
                placeholder="प्रश्न विचारा (मराठी, हिंदी, or English)..."
                disabled={isLoading}
                className="flex-1 text-xs border border-slate-300 rounded-lg px-3 py-2.5 focus:outline-none focus:ring-2 focus:ring-amber-500 focus:border-amber-500 bg-slate-50/50"
                aria-label="Nirdeshak query input"
              />
              <button
                onClick={() => handleSendQuery()}
                disabled={isLoading || !inputQuery.trim()}
                className="bg-amber-600 hover:bg-amber-700 disabled:opacity-50 text-white p-2.5 rounded-lg transition-colors cursor-pointer"
                aria-label="Send Query"
              >
                <MaterialIcon name="send" size="sm" />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* "Explain This Number" Modal */}
      {explainedTool && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="bg-white rounded-xl shadow-2xl border border-slate-200 max-w-md w-full p-5 space-y-3">
            <div className="flex items-center justify-between border-b pb-2">
              <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                <MaterialIcon name="description" size="sm" className="text-amber-600" />
                Data Provenance & Calculation Context
              </h4>
              <button
                onClick={() => setExplainedTool(null)}
                className="text-slate-400 hover:text-slate-700"
              >
                <MaterialIcon name="close" size="sm" />
              </button>
            </div>
            <div className="text-xs text-slate-600 space-y-2">
              <p>
                <strong>Governed Data Service:</strong> {explainedTool.tool}
              </p>
              {explainedTool.sourceStatus && (
                <p>
                  <strong>Source Status:</strong>{' '}
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-bold uppercase ${
                      explainedTool.sourceStatus === 'live'
                        ? 'bg-emerald-100 text-emerald-800'
                        : 'bg-amber-100 text-amber-800'
                    }`}
                  >
                    {explainedTool.sourceStatus}
                  </span>
                  {explainedTool.asOf && (
                    <span className="text-slate-400 ml-1">
                      (as of {new Date(explainedTool.asOf).toLocaleTimeString()})
                    </span>
                  )}
                </p>
              )}
              <p>
                This metric is grounded directly in the verified PostgreSQL 16 database and 100-Point Composite Scoring Engine.
              </p>
              <pre className="p-2.5 bg-slate-100 rounded text-[11px] font-mono overflow-x-auto max-h-48 text-slate-800">
                {JSON.stringify(explainedTool.data, null, 2)}
              </pre>
              {explainedTool.sourceUrl && (
                <div className="pt-2">
                  <a
                    href={explainedTool.sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-700 text-white font-medium text-xs transition-colors"
                  >
                    <MaterialIcon name="open_in_new" size="xs" />
                    Open in Sources Viewer ({explainedTool.sourceUrl})
                  </a>
                </div>
              )}
            </div>
            <div className="flex justify-end pt-2">
              <button
                onClick={() => setExplainedTool(null)}
                className="text-xs font-bold px-3 py-1.5 bg-slate-900 text-white rounded-lg hover:bg-slate-800"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
};
