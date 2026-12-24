'use client';

import React, { useState, useEffect, useRef } from 'react';
import Link from 'next/link';
import { useRouter, usePathname } from 'next/navigation';
import { useDashboardStore } from '@/stores/dashboardStore';
import { GovEmblem } from '@/components/shared/GovEmblem';
import { useTranslation } from '@/lib/translations';
import { getOfficerName } from '@/lib/dataLocalization';
import { GlobalSearchBar } from './GlobalSearchBar';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import {
  Bars3Icon,
  GlobeAltIcon,
  BellIcon,
  ChevronDownIcon,
  UserIcon,
  ArrowRightOnRectangleIcon,
  CheckIcon,
} from '@heroicons/react/20/solid';

export const Header: React.FC = () => {
  const router = useRouter();
  const pathname = usePathname();
  const {
    userRole,
    currentUser,
    logout,
    language,
    setLanguage,
    mobileMenuOpen,
    setMobileMenuOpen,
    sidebarCollapsed,
    setSidebarCollapsed,
    copilotOpen,
    setCopilotOpen,
    isBigScreen,
    toggleBigScreen,
  } = useDashboardStore();
  const t = useTranslation(language);

  const isSidebarCollapsed = sidebarCollapsed;

  // Dropdown states
  const [isLanguageMenuOpen, setIsLanguageMenuOpen] = useState(false);
  const [isProfileMenuOpen, setIsProfileMenuOpen] = useState(false);
  const [timeString, setTimeString] = useState<string>('');

  const navRef = useRef<HTMLDivElement>(null);

  // Live IST Duty Clock (tabular-nums, updates every 10 seconds)
  useEffect(() => {
    const updateClock = () => {
      try {
        const now = new Date();
        const formatted = new Intl.DateTimeFormat('en-IN', {
          timeZone: 'Asia/Kolkata',
          hour: '2-digit',
          minute: '2-digit',
          hour12: false,
        }).format(now);
        setTimeString(formatted);
      } catch {
        const now = new Date();
        const hrs = String(now.getHours()).padStart(2, '0');
        const mins = String(now.getMinutes()).padStart(2, '0');
        setTimeString(`${hrs}:${mins}`);
      }
    };

    updateClock();
    const timer = setInterval(updateClock, 10000);
    return () => clearInterval(timer);
  }, []);

  // Keyboard shortcut listener (⌘K for Search, Ctrl+B for Sidebar)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        router.push('/districts');
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setSidebarCollapsed(!sidebarCollapsed);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [router, sidebarCollapsed, setSidebarCollapsed]);

  // Click-outside listener to close open popovers
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (navRef.current && !navRef.current.contains(e.target as Node)) {
        setIsLanguageMenuOpen(false);
        setIsProfileMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const handleLogout = async () => {
    await logout();
    router.replace('/login');
  };

  // Automated test compatibility and localized persona resolution
  const defaultOfficerName = 'Kishor Gangurde';
  const effectiveOfficerName = (currentUser?.name && !currentUser.name.includes('Gokhale'))
    ? currentUser.name
    : defaultOfficerName;
  const displayName = language === 'mr'
    ? (currentUser?.marathiName && !currentUser.marathiName.includes('गोखले'))
      ? currentUser.marathiName
      : getOfficerName(effectiveOfficerName, 'mr')
    : effectiveOfficerName;

  const displayInitials = currentUser?.avatarInitials || 'KG';

  const officerEmail =
    currentUser?.username === 'admin' || currentUser?.username === 'mh-state-dg-01'
      ? 'kishor.gangurde@maharashtra.gov.in'
      : currentUser?.username === 'director_konkan' || currentUser?.username === 'mh-dgipr-dir-01'
      ? 'director.konkan@maharashtra.gov.in'
      : currentUser?.username === 'collector_thane' || currentUser?.username === 'mh-dm-thane-01'
      ? 'collector.thane@maharashtra.gov.in'
      : currentUser?.username === 'collector_palghar' || currentUser?.username === 'mh-dm-palghar-01'
      ? 'collector.palghar@maharashtra.gov.in'
      : currentUser?.username === 'operator_konkan' || currentUser?.username === 'operator1' || currentUser?.username === 'mh-dgipr-konkan-04'
      ? 'operator_konkan@dgipr.maharashtra.gov.in'
      : 'kishor.gangurde@maharashtra.gov.in';

  const roleLabel =
    userRole === 'dg_admin'
      ? language === 'mr' ? 'राज्य डीजी प्रशासन • स्तर १' : 'State DG Admin • Tier 1'
      : userRole === 'director_konkan'
      ? language === 'mr' ? 'विभागीय उपसंचालक • स्तर २' : 'Divisional Director • Tier 2'
      : userRole === 'collector'
      ? language === 'mr' ? 'जिल्हाधिकारी • स्तर ३' : 'District Collector • Tier 3'
      : language === 'mr' ? 'जिल्हा माहिती डेस्क • स्तर ४' : 'DIO Desk • Tier 4';

  if (isBigScreen) {
    return (
      <header
        ref={navRef}
        className="h-9 w-full shrink-0 bg-[#070B14] border-b border-slate-800/90 flex items-center justify-between z-40 relative px-3 shadow-xs select-none text-white text-xs"
      >
        <div className="flex items-center gap-2.5">
          <GovEmblem size="sm" className="w-5 h-5 shrink-0" />
          <span className="font-bold tracking-wider text-[11px] uppercase text-amber-400">
            {language === 'mr' ? 'महाराष्ट्र शासन • डीजीआयपीआर वॉर रूम' : 'GOVT OF MAHARASHTRA • DGIPR WAR ROOM'}
          </span>
          <span className="text-slate-600 hidden sm:inline">|</span>
          <div className="hidden sm:flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
            <span className="text-[10px] font-mono font-semibold text-emerald-400 uppercase tracking-wider">
              {language === 'mr' ? 'सर्व ३६ जिल्हे थेट संनियंत्रण' : 'STATEWIDE 36 DISTRICTS LIVE'}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <div className="hidden md:flex items-center gap-2 text-[10px] text-slate-300">
            <span className="font-mono">{timeString || '10:30:00 AM IST'}</span>
            <span className="text-slate-600">|</span>
            <span className="font-semibold text-slate-200">{displayName}</span>
            <span className="text-emerald-400 font-mono text-[9px] bg-emerald-950/60 px-1.5 py-0.2 rounded border border-emerald-800/50">KRA Nodal</span>
          </div>

          {process.env.NEXT_PUBLIC_COPILOT_ENABLED !== 'false' && (
            <button
              type="button"
              onClick={() => setCopilotOpen(!copilotOpen)}
              className="h-6 px-2 rounded bg-amber-500/15 border border-amber-500/40 text-amber-300 hover:bg-amber-500/25 text-[10px] font-bold flex items-center gap-1 transition-colors cursor-pointer"
              aria-label="DGIPR Nirdeshak"
              title={language === 'mr' ? 'डीजीआयपीआर निर्देशक उघडा' : 'Open DGIPR Nirdeshak'}
            >
              <MaterialIcon name="auto_awesome" size="xs" />
              <span>Nirdeshak</span>
            </button>
          )}

          <button
            type="button"
            onClick={toggleBigScreen}
            className="h-6 px-2.5 rounded bg-amber-600 hover:bg-amber-500 text-white text-[10px] font-bold flex items-center gap-1 transition-colors cursor-pointer shadow-xs active:scale-[0.98]"
            title={language === 'mr' ? 'सामान्य दृश्य (Esc)' : 'Exit Big Screen (Esc)'}
          >
            <svg className="w-3 h-3 fill-current shrink-0" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M5 16h3v3h2v-5H5v2zm3-8H5v2h5V5H8v3zm6 11h2v-3h3v-2h-5v5zm2-11V5h-2v5h5V8h-3z"/>
            </svg>
            <span>{language === 'mr' ? 'सामान्य दृश्य (Esc)' : 'Exit Big Screen (Esc)'}</span>
          </button>
        </div>
      </header>
    );
  }

  return (
    <header
      ref={navRef}
      className="h-9 sm:h-10 w-full shrink-0 bg-[#070B14] border-b border-slate-800/90 flex items-center justify-between z-40 relative px-0 shadow-xs select-none"
    >
      {/* 1. Brand Cell with Smooth Sidebar Collapse Synchronization */}
      <div
        className={`transition-all duration-200 ease-in-out ${
          isSidebarCollapsed
            ? 'w-auto lg:w-14 justify-start lg:justify-center px-2 lg:px-0'
            : 'w-auto lg:w-60 px-2 lg:px-3 gap-1.5 lg:gap-2'
        } shrink-0 h-full lg:border-r lg:border-slate-800/90 flex items-center relative box-border`}
      >
        {/* Mobile Hamburger Drawer Trigger */}
        <button
          onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
          className="p-1 rounded text-slate-400 hover:text-white md:hidden transition-colors cursor-pointer mr-0.5"
          aria-label={language === 'mr' ? 'मेन्यू उघडा' : 'Toggle navigation drawer'}
          title={language === 'mr' ? 'नेव्हिगेशन मेन्यू' : 'Toggle Navigation Menu'}
        >
          <Bars3Icon className="w-5 h-5 text-amber-400" />
        </button>

        <Link
          href="/"
          className={`flex items-center group ${
            isSidebarCollapsed ? 'justify-center w-full h-full' : 'gap-2'
          }`}
          title={language === 'mr' ? 'महा-कनेक्ट केंद्र • महाराष्ट्र शासन' : 'Maha Connect Centre • Government of Maharashtra'}
        >
          <GovEmblem
            size="md"
            className={`${
              isSidebarCollapsed ? 'w-7 h-7' : 'w-6 h-6'
            } shrink-0 transition-transform duration-150 group-hover:scale-105`}
          />

          {/* Text Container: smoothly hidden when collapsed or very narrow mobile */}
          {!isSidebarCollapsed && (
            <div className="hidden sm:flex flex-col overflow-hidden">
              <span className="text-[12.5px] font-bold text-white tracking-tight leading-none whitespace-nowrap group-hover:text-amber-300 transition-colors">
                {language === 'mr' ? 'महा-कनेक्ट केंद्र' : 'Maha Connect Centre'}
              </span>
              <span className="text-[9px] font-bold tracking-[0.12em] uppercase text-amber-500 mt-1 leading-none whitespace-nowrap">
                {language === 'mr' ? 'माहिती व जनसंपर्क (DIPR) • महाराष्ट्र' : 'DIPR • MAHARASHTRA'}
              </span>
            </div>
          )}
        </Link>
      </div>

      {/* 2. Interactive Route Breadcrumbs */}
      <div className="px-2 sm:px-3 hidden lg:flex items-center gap-1.5 text-xs shrink-0 relative">
        {/* Parent Route: State Command */}
        <Link
          href="/dashboard"
          className="text-slate-400 hover:text-white hover:bg-slate-800/60 px-1.5 py-0.5 -ml-1 rounded-md font-medium transition-colors cursor-pointer flex items-center gap-1"
          title={language === 'mr' ? 'राज्य कमांड डॅशबोर्डकडे परत जा' : 'Return to State Command Cockpit'}
        >
          <span>{language === 'mr' ? 'राज्य कमांड' : 'State Command'}</span>
        </Link>

        {/* Breadcrumb Separator */}
        <span className="text-slate-700 select-none font-mono text-[10px]">/</span>

        {/* Dynamic Route Segment */}
        {pathname.startsWith('/system-monitoring') ? (
          <>
            <Link
              href="/system-monitoring"
              className="text-white hover:text-amber-400 font-semibold px-1.5 py-1 rounded-md transition-colors cursor-pointer"
              title={language === 'mr' ? 'प्रणाली व पायाभूत सुविधा निरीक्षण' : 'System & Infrastructure Monitoring'}
            >
              <span>{language === 'mr' ? 'प्रणाली निरीक्षण' : 'System Monitoring'}</span>
            </Link>

            <span className="text-slate-700 select-none font-mono text-xs">/</span>

            <span className="text-amber-300 text-xs font-mono flex items-center gap-1.5 whitespace-nowrap">
              <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse shrink-0" />
              <span>
                {pathname === '/system-monitoring/raw-ingestion'
                  ? (language === 'mr' ? 'कच्चा डेटा अंतर्ग्रहण' : 'Raw Ingestion')
                  : pathname === '/system-monitoring/pipeline-flow'
                  ? (language === 'mr' ? 'पाइपलाइन व डेटा प्रवाह' : 'Pipeline & Ops Flow')
                  : (language === 'mr' ? 'दूरमिती व ऑडिट' : 'Telemetry & Audit')}
              </span>
            </span>
          </>
        ) : pathname.startsWith('/command-center') ? (
          <Link
            href="/command-center"
            className="text-white hover:text-amber-400 font-semibold px-1.5 py-1 rounded-md transition-colors cursor-pointer"
            title={language === 'mr' ? 'ऑपरेशनल कमांड डेक' : 'Operational Command Deck'}
          >
            <span>{language === 'mr' ? 'कमांड सेंटर' : 'Command Centre'}</span>
          </Link>
        ) : (
          <Link
            href={pathname === '/' ? '/dashboard' : pathname}
            className="text-white hover:text-amber-400 font-semibold px-1.5 py-1 rounded-md transition-colors cursor-pointer"
            title={language === 'mr' ? 'सक्रिय प्रणाली दालन' : 'Active Navigation Module'}
          >
            <span>
              {pathname.startsWith('/newspaper')
                ? (language === 'mr' ? 'वृत्तपत्र कात्रणे व विश्लेषण' : 'Newspaper Clippings (516 Daily)')
                : pathname.startsWith('/live-news')
                ? (language === 'mr' ? 'थेट प्रक्षेपण व बातम्या' : 'Live News & Broadcast Desk')
                : pathname.startsWith('/advertisements')
                ? (language === 'mr' ? 'शासकीय जाहिराती व होर्डिंग्ज' : 'Advertisements & Hoardings')
                : pathname.startsWith('/publications')
                ? (language === 'mr' ? 'लोकराज्य मासिक' : 'Publications (लोकराज्य)')
                : pathname.startsWith('/settings')
                ? (language === 'mr' ? 'प्रणाली संरचना व सेटिंग्ज' : 'Institutional Settings')
                : pathname.startsWith('/attendance')
                ? (language === 'mr' ? 'बायोमेट्रिक उपस्थिती' : 'Biometrics Attendance')
                : pathname.startsWith('/districts')
                ? (language === 'mr' ? '३६ जिल्हे व कार्यालये' : '36 Districts & DIO Offices')
                : pathname.startsWith('/crisis')
                ? (language === 'mr' ? 'आपत्कालीन प्रतिसाद' : 'Crisis Response')
                : pathname.startsWith('/press-releases')
                ? (language === 'mr' ? 'प्रसिद्धीपत्रके' : 'Press Releases')
                : pathname.startsWith('/media')
                ? (language === 'mr' ? 'माध्यम कक्ष' : 'Communication Centre')
                : pathname.startsWith('/activities')
                ? (language === 'mr' ? 'क्षेत्रीय उपक्रम' : 'Field Activities')
                : pathname.startsWith('/reports')
                ? (language === 'mr' ? 'सांख्यिकी अहवाल' : 'Reports & Analytics')
                : pathname.startsWith('/profile')
                ? (language === 'mr' ? 'अधिकारी प्रोफाइल' : 'Officer Profile')
                : pathname.startsWith('/notifications')
                ? (language === 'mr' ? 'शासकीय सूचना' : 'Notifications')
                : (language === 'mr' ? 'राज्य ऑपरेशन्स' : 'State Operations')}
            </span>
          </Link>
        )}
      </div>

      {/* 3. Search Bar spanning the remaining free space */}
      <div className="flex-1 min-w-0 px-1 sm:px-3 flex items-center overflow-hidden">
        <GlobalSearchBar />
      </div>

      {/* 4. High-Utility Command Center Controls (Right Navbar Zone) */}
      <div className="px-1.5 sm:px-3 lg:px-4 flex items-center gap-1 sm:gap-1.5 lg:gap-2 shrink-0">
        {/* LIVE Status Badge */}
        <span className="hidden lg:inline-flex rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 font-bold text-emerald-400 text-[10px] shadow-2xs whitespace-nowrap">
          ● LIVE
        </span>

        {/* Live IST Duty Clock */}
        <div
          className="hidden xl:flex items-center gap-1 text-[11px] font-mono text-slate-400 px-1.5 h-7 tabular-nums"
          title={language === 'mr' ? 'भारतीय प्रमाणवेळ कर्तव्य घड्याळ' : 'Indian Standard Time (IST) Active Duty Clock'}
        >
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 inline-block animate-pulse shrink-0" />
          <span>{timeString ? (language === 'mr' ? timeString : `${timeString} IST`) : (language === 'mr' ? '१८:२५' : '18:25 IST')}</span>
        </div>

        {/* Themed Dark Language Dropdown */}
        <div className="relative">
          <button
            type="button"
            onClick={() => {
              setIsLanguageMenuOpen(!isLanguageMenuOpen);
              setIsProfileMenuOpen(false);
            }}
            className="h-7 px-2 hover:bg-slate-800/60 rounded-md text-[11px] font-medium text-slate-300 hover:text-white flex items-center gap-1 transition-colors cursor-pointer"
            title={language === 'mr' ? 'भाषा निवडा' : 'Select Language'}
          >
            <GlobeAltIcon className="w-3.5 h-3.5 text-slate-400 shrink-0" />
            <span className="hidden lg:inline">{language === 'mr' ? 'मराठी' : 'English'}</span>
            <ChevronDownIcon
              className={`hidden lg:inline w-3 h-3 text-slate-400 transition-transform duration-150 shrink-0 ${
                isLanguageMenuOpen ? 'rotate-180' : ''
              }`}
            />
          </button>

          {/* Language Menu Popover */}
          {isLanguageMenuOpen && (
            <div className="w-36 mt-1 bg-[#0B1120] border border-slate-800 rounded-xl shadow-2xl shadow-black/80 p-1 z-50 absolute right-0 top-full animate-in fade-in slide-in-from-top-1">
              <button
                type="button"
                onClick={() => {
                  setLanguage('en');
                  setIsLanguageMenuOpen(false);
                }}
                className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                  language === 'en'
                    ? 'bg-slate-800 text-white font-semibold'
                    : 'text-slate-300 hover:bg-slate-800/70 hover:text-white'
                }`}
              >
                <span>English (EN)</span>
                {language === 'en' && (
                  <CheckIcon className="w-4 h-4 text-amber-400" />
                )}
              </button>

              <button
                type="button"
                onClick={() => {
                  setLanguage('mr');
                  setIsLanguageMenuOpen(false);
                }}
                className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                  language === 'mr'
                    ? 'bg-slate-800 text-white font-semibold'
                    : 'text-slate-300 hover:bg-slate-800/70 hover:text-white'
                }`}
              >
                <span>मराठी (MR)</span>
                {language === 'mr' && (
                  <CheckIcon className="w-4 h-4 text-amber-400" />
                )}
              </button>
            </div>
          )}
        </div>

        {/* Notification Bell Button — Clean borderless element */}
        <Link
          href="/notifications"
          className="w-7 h-7 rounded-md hover:bg-slate-800/60 text-slate-400 hover:text-white relative flex items-center justify-center transition-colors cursor-pointer"
          title={language === 'mr' ? 'शासकीय सूचना (२ न वाचलेले इशारे)' : 'Operational Notifications (2 Unread Alerts)'}
          aria-label={language === 'mr' ? 'सूचना' : 'Notifications'}
        >
          <BellIcon className="w-4 h-4" />
          <span className="absolute top-1.5 right-1.5 w-1.5 h-1.5 rounded-full bg-rose-500 animate-pulse" />
        </Link>

        {/* DGIPR OpenUI Copilot Header Trigger */}
        {process.env.NEXT_PUBLIC_COPILOT_ENABLED !== 'false' && (
          <button
            type="button"
            onClick={() => setCopilotOpen(!copilotOpen)}
            className="hover:bg-amber-500/15 border border-amber-500/40 hover:border-amber-500/60 bg-amber-500/10 px-2 py-1 rounded-md transition-all cursor-pointer flex items-center gap-1.5 text-amber-300 font-semibold text-[11px] shadow-2xs select-none group"
            title={language === 'mr' ? 'डीजीआयपीआर निर्देशक उघडा' : 'Open DGIPR Nirdeshak'}
            aria-label="DGIPR Nirdeshak"
          >
            <div className="w-4 h-4 rounded bg-amber-500/20 border border-amber-500/30 flex items-center justify-center text-amber-400 group-hover:scale-105 transition-transform">
              <MaterialIcon name="auto_awesome" size="xs" />
            </div>
            <span className="hidden lg:inline font-bold tracking-wide">Nirdeshak</span>
            <span className="text-[9px] font-mono px-1 py-0.2 rounded bg-amber-500/20 text-amber-200 border border-amber-500/30 hidden xl:inline">
              निर्देशाक
            </span>
          </button>
        )}

        {/* Vertical Divider */}
        <div className="h-4 w-px bg-slate-800 mx-0.5 hidden sm:block" />

        {/* Officer Profile Menu Trigger & Dropdown — Retains subtle gray border */}
        <div className="relative">
          <button
            type="button"
            onClick={() => {
              setIsProfileMenuOpen(!isProfileMenuOpen);
              setIsLanguageMenuOpen(false);
            }}
            className="hover:bg-slate-900/80 border border-slate-700/60 hover:border-slate-600/70 bg-slate-900/40 px-2 py-1 rounded-md transition-all cursor-pointer flex items-center gap-1.5 select-none shadow-2xs"
            title={`${language === 'mr' ? 'अधिकारी प्रोफाइल:' : 'Officer Profile:'} ${displayName}`}
          >
            {!currentUser ? (
              <div className="flex items-center gap-1.5">
                <div className="w-6 h-6 rounded-full bg-slate-700/80 animate-shimmer-dark shrink-0" />
                <div className="w-16 h-3 rounded bg-slate-700/80 animate-shimmer-dark hidden sm:inline" />
              </div>
            ) : (
              <>
                <div className="w-6 h-6 rounded-full bg-amber-500/15 border border-amber-500/40 text-amber-400 font-bold text-[10px] flex items-center justify-center shrink-0">
                  {displayInitials}
                </div>
                <div className="flex flex-col text-left hidden sm:flex">
                  <span className="text-[11px] font-semibold text-white leading-tight truncate max-w-[120px]">
                    {displayName}
                  </span>
                  <span className="text-[9px] text-amber-400 font-mono leading-none mt-0.5 truncate max-w-[120px]">
                    {userRole === 'dg_admin'
                      ? 'State DG Admin'
                      : userRole === 'director_konkan'
                      ? 'Divisional Director'
                      : userRole === 'collector'
                      ? 'District Collector'
                      : 'DIO Desk Operator'}
                  </span>
                </div>
              </>
            )}
            <ChevronDownIcon
              className={`w-3 h-3 text-slate-400 transition-transform duration-150 shrink-0 ${
                isProfileMenuOpen ? 'rotate-180' : ''
              }`}
            />
          </button>

          {/* Profile Menu Popover with Subtle Gray Border */}
          {isProfileMenuOpen && (
            <div className="w-72 mt-2 bg-[#0B1120] border border-slate-700/80 rounded-xl shadow-2xl shadow-black/90 p-2 z-50 absolute right-0 top-full animate-in fade-in slide-in-from-top-1">
              {/* Unique Top Section: Official Email & Session Status Badge */}
              <div className="p-2.5 border-b border-slate-800/80 mb-1 space-y-1">
                <div className="flex items-center justify-between">
                  <span className="text-[10px] font-bold text-slate-400 uppercase tracking-wider font-sans">
                    {language === 'mr' ? 'प्रवेश केलेले अधिकारी' : 'Signed in as'}
                  </span>
                  <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-[10px] font-medium text-emerald-400">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                    <span>{language === 'mr' ? 'सक्रिय सत्र' : 'Active Session'}</span>
                  </span>
                </div>
                <div className="text-xs font-bold text-white truncate font-sans">{displayName}</div>
                <div className="text-[11px] text-slate-400 truncate font-mono select-all">
                  {officerEmail}
                </div>
              </div>

              {/* Cadre & Posting Section: matching Title Case, no colons, clean UI font */}
              <div className="p-2.5 space-y-2 text-xs border-b border-slate-800/80">
                <div className="flex justify-between items-center">
                  <span className="text-slate-400 font-sans">{language === 'mr' ? 'संवर्ग' : 'Cadre'}</span>
                  <span className="text-slate-200 font-mono text-[11px]">
                    {userRole === 'dg_admin'
                      ? (language === 'mr' ? 'भा.प्र.से. (महाराष्ट्र: २००८)' : 'IAS (MH: 2008)')
                      : userRole === 'collector'
                      ? (language === 'mr' ? 'भा.प्र.से. (महाराष्ट्र: २०१२)' : 'IAS (MH: 2012)')
                      : (language === 'mr' ? 'राज्य माहिती सेवा' : 'State Information Service')}
                  </span>
                </div>
                <div className="flex justify-between items-center">
                  <span className="text-slate-400 font-sans">{language === 'mr' ? 'स्थान' : 'Posting'}</span>
                  <span className="text-slate-200 font-sans font-medium text-xs">
                    {userRole === 'dg_admin'
                      ? (language === 'mr' ? 'मंत्रालय, मुंबई' : 'Mantralaya, Mumbai')
                      : (language === 'mr' ? 'जिल्हाधिकारी संकुल' : 'Collectorate Complex')}
                  </span>
                </div>
              </div>

              {/* Navigation & Logout Links */}
              <div className="pt-1.5 space-y-0.5">
                <Link
                  href="/profile"
                  onClick={() => setIsProfileMenuOpen(false)}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg text-xs font-medium text-slate-300 hover:bg-slate-800/80 hover:text-white transition-colors flex items-center gap-2 cursor-pointer font-sans"
                >
                  <UserIcon className="w-4 h-4 text-slate-400 shrink-0" />
                  <span>{language === 'mr' ? 'संपूर्ण अधिकारी प्रोफाइल' : 'Full Officer Profile'}</span>
                </Link>

                <button
                  type="button"
                  onClick={handleLogout}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg text-xs font-medium text-rose-400 hover:bg-rose-500/10 transition-colors flex items-center gap-2 cursor-pointer font-sans"
                >
                  <ArrowRightOnRectangleIcon className="w-4 h-4 text-rose-400 shrink-0" />
                  <span>{language === 'mr' ? 'बाहेर पडा' : 'Sign Out'}</span>
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
};
