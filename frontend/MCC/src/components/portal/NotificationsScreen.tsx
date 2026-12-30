'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { getAlertInbox, markAlertRead, markAllAlertsRead, type AlertInbox, type StoredAlert } from '@/api/alerts';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { MAHARASHTRA_36_DISTRICTS } from '@/lib/liveEndpoints';
import { useDashboardStore } from '@/stores/dashboardStore';

const CARD = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm';
const BUTTON = 'rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50';
const TAG = 'rounded-full px-2 py-0.5 text-[11px] font-semibold';
const REFRESH_MS = 60_000;

const TEXT = {
  en: {
    title: 'Notifications', intro: 'Alerts for your area. Each stays here until the problem ends.', loading: 'Loading…',
    off: 'Alerts are switched off.', none: 'Nothing to report.', unavailable: 'Alerts are unavailable right now.',
    unread: 'Unread', markRead: 'Mark as read', markAll: 'Mark all as read', ended: 'Ended', showEnded: 'Show ended alerts',
    critical: 'Critical', high: 'High', state: 'Maharashtra', since: 'Since {time}', rumours: 'Open rumour desk', news: 'Open live news',
    spikeTitle: 'Negative news share', spikeBody: '{negative} of {total} recent news stories with a tone are negative ({percent}%). The count includes unverified news.',
    rumourTitle: 'Rumour waiting for an answer', lateTitle: 'Rumour past the 90-minute limit', rumourBody: 'Open for {minutes} minutes without an answer.',
    other: 'Alert',
  },
  mr: {
    title: 'सूचना', intro: 'तुमच्या क्षेत्रातील इशारे. समस्या संपेपर्यंत प्रत्येक इशारा येथे राहतो.', loading: 'लोड होत आहे…',
    off: 'इशारे बंद आहेत.', none: 'कळवण्यासारखे काही नाही.', unavailable: 'इशारे सध्या उपलब्ध नाहीत.',
    unread: 'न वाचलेले', markRead: 'वाचले म्हणून खूण करा', markAll: 'सर्व वाचले म्हणून खूण करा', ended: 'संपले', showEnded: 'संपलेले इशारे दाखवा',
    critical: 'अतिगंभीर', high: 'उच्च', state: 'महाराष्ट्र', since: '{time} पासून', rumours: 'अफवा कक्ष उघडा', news: 'थेट बातम्या उघडा',
    spikeTitle: 'नकारात्मक बातम्यांचे प्रमाण', spikeBody: 'भावनानिश्चिती झालेल्या अलीकडील {total} पैकी {negative} बातम्या नकारात्मक आहेत ({percent}%). या संख्येत पडताळणी न झालेल्या बातम्यांचाही समावेश आहे.',
    rumourTitle: 'अफवेला उत्तर बाकी', lateTitle: 'अफवेची 90 मिनिटांची मुदत संपली', rumourBody: '{minutes} मिनिटांपासून उत्तर दिलेले नाही.',
    other: 'इशारा',
  },
};
type Labels = (typeof TEXT)['en'];

const timeOf = (value: string) =>
  new Date(value).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });

function describe(alert: StoredAlert, text: Labels) {
  const { negative = 0, total = 0, share = 0, minutes_open: minutes = 0 } = alert.details;
  if (alert.rule_id === 'negative_sentiment_spike') {
    const body = text.spikeBody.replace('{negative}', String(negative)).replace('{total}', String(total))
      .replace('{percent}', String(Math.round(share * 100)));
    return { title: text.spikeTitle, body, href: '/live-news', link: text.news };
  }
  if (alert.rule_id === 'rumor_sla_breach_risk') {
    return { title: minutes >= 90 ? text.lateTitle : text.rumourTitle, body: text.rumourBody.replace('{minutes}', String(minutes)), href: '/rumours', link: text.rumours };
  }
  return { title: text.other, body: '', href: '/live-news', link: text.news };
}

export const NotificationsScreen: React.FC = () => {
  const { language } = useDashboardStore();
  const text = TEXT[language === 'mr' ? 'mr' : 'en'];
  const [inbox, setInbox] = useState<AlertInbox | null>(null);
  const [failed, setFailed] = useState(false);
  const [showEnded, setShowEnded] = useState(false);

  const tab = useRef(showEnded);

  const load = useCallback(async () => {
    try {
      const next = await getAlertInbox(showEnded ? 'all' : 'open');
      if (tab.current !== showEnded) return; // The tab changed while this was on its way.
      setInbox(next);
      setFailed(false);
    } catch {
      if (tab.current === showEnded) setFailed(true);
    }
  }, [showEnded]);

  useEffect(() => {
    const first = setTimeout(load, 0);
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [load]);

  const mark = async (request: Promise<unknown>) => {
    try {
      await request;
      await load();
    } catch {
      setFailed(true);
    }
  };

  const districtName = (code: string | null) => {
    const district = MAHARASHTRA_36_DISTRICTS.find((item) => item.code === code);
    if (!district) return code ?? text.state;
    return language === 'mr' ? district.nameMr : district.name;
  };

  return (
    <div className="mx-auto w-full max-w-4xl space-y-4 p-4 sm:p-5">
      <div className={`${CARD} flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between`}>
        <div>
          <h1 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <MaterialIcon name="notifications" size="sm" className="text-gov-primary" />
            {text.title}
            {inbox?.enabled && inbox.unread > 0 && <span className={`${TAG} bg-amber-100 text-amber-900`}>{text.unread}: {inbox.unread}</span>}
          </h1>
          <p className="mt-0.5 text-xs text-slate-500">{text.intro}</p>
        </div>
        {inbox?.enabled && inbox.unread > 0 && (
          <button type="button" className={`${BUTTON} self-start`} onClick={() => mark(markAllAlertsRead())}>{text.markAll}</button>
        )}
      </div>

      {failed && <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">{text.unavailable}</p>}
      {!inbox && !failed && <p role="status" className={`${CARD} text-xs text-slate-500`}>{text.loading}</p>}
      {inbox && !inbox.enabled && <p className={`${CARD} text-xs text-slate-700`}>{text.off}</p>}

      {inbox?.enabled && (
        <>
          <label className="flex items-center gap-2 text-xs text-slate-600">
            <input type="checkbox" checked={showEnded} onChange={(event) => { tab.current = event.target.checked; setShowEnded(tab.current); }} />
            {text.showEnded}
          </label>
          {inbox.alerts.length === 0 && !failed && <p className={`${CARD} text-xs text-slate-700`}>{text.none}</p>}
          <ul className="space-y-2">
            {inbox.alerts.map((alert) => {
              const { title, body, href, link } = describe(alert, text);
              const critical = alert.severity === 'critical';
              return (
                <li key={alert.id} className={`${CARD} space-y-2 text-xs ${alert.read ? '' : 'border-l-4 border-l-amber-500'}`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`${TAG} ${critical ? 'bg-rose-100 text-rose-800' : 'bg-amber-100 text-amber-900'}`}>
                      {critical ? text.critical : text.high}
                    </span>
                    {!alert.read && <span className={`${TAG} bg-slate-900 text-white`}>{text.unread}</span>}
                    {alert.closed_at && <span className={`${TAG} bg-slate-200 text-slate-700`}>{text.ended}</span>}
                    <span className="font-semibold text-slate-700">{districtName(alert.district_code)}</span>
                  </div>
                  <p className="text-sm font-semibold text-slate-900">{title}</p>
                  <p className="text-slate-700">{body}</p>
                  <p className="text-slate-500">
                    {text.since.replace('{time}', timeOf(alert.first_seen_at))}
                    {alert.closed_at && <> · {text.ended} {timeOf(alert.closed_at)}</>}
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <Link href={href} className={BUTTON} onClick={() => { if (!alert.read) void mark(markAlertRead(alert.id)); }}>{link}</Link>
                    {!alert.read && <button type="button" className={BUTTON} onClick={() => mark(markAlertRead(alert.id))}>{text.markRead}</button>}
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
};
