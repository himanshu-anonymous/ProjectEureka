'use client';

import React from 'react';
import { useDashboardStore } from '@/stores/dashboardStore';
import { displayValue } from '@/lib/displayValue';
import { NotConnectedButton } from '@/components/shared/NotConnectedButton';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { DIO_DIRECTORY } from '@/data/dashboardData';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { getOfficerName, getOfficerRole, getDivisionName } from '@/lib/dataLocalization';

export const DIODataDrawer: React.FC = () => {
  const { selectedDistrictId, districts, language } = useDashboardStore();

  const dioInfo = DIO_DIRECTORY[selectedDistrictId];
  const cpi = districts.find((d) => d.id === selectedDistrictId)?.cpi;

  if (!dioInfo) {
    return (
      <p role="status" className="p-3.5 text-xs text-content-secondary">
        {language === 'mr' ? 'या जिल्ह्याच्या माहिती अधिकाऱ्याचा तपशील उपलब्ध नाही.' : 'No information officer record for this district.'}
      </p>
    );
  }

  const officerDisplay = getOfficerName(dioInfo.officerName, language);
  const designationDisplay =
    getOfficerRole(dioInfo.officerName, language) ||
    (language === 'mr' ? 'जिल्हा माहिती अधिकारी' : dioInfo.designation);
  const divisionDisplay = getDivisionName(dioInfo.division, language);
  const statusDisplay =
    dioInfo.status === 'Active'
      ? language === 'mr'
        ? 'सक्रिय'
        : 'Active'
      : language === 'mr'
      ? 'स्टँडबाय'
      : dioInfo.status;

  const lastActiveDisplay =
    language === 'mr'
      ? dioInfo.lastActive.replace('min ago', 'मि. पूर्वी').replace('hour ago', 'तासापूर्वी')
      : dioInfo.lastActive;

  return (
    <div className="bg-surface-secondary border border-borderLine-subtle rounded-md p-3.5 space-y-3">
      {/* DIO Header */}
      <div className="flex items-center justify-between border-b border-borderLine-subtle pb-2">
        <div className="flex items-center gap-2">
          <div className="w-7 h-7 rounded-full bg-surface border border-borderLine-standard flex items-center justify-center font-bold text-xs text-content-primary">
            <MaterialIcon name="person" size="xs" />
          </div>
          <div>
            <div className="text-xs font-bold text-content-primary flex items-center gap-1.5">
              <span>{officerDisplay}</span>
              <span className="text-[10px] font-normal text-content-secondary">
                ({designationDisplay})
              </span>
            </div>
            <div className="text-[10px] text-content-muted">
              {divisionDisplay} • {language === 'mr' ? 'जिल्हा मुख्यालय' : 'District Headquarter'}
            </div>
          </div>
        </div>

        <SampleDataBadge />
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-content-primary whitespace-nowrap">
          <span
            className={`w-1.5 h-1.5 rounded-full shrink-0 ${
              dioInfo.status === 'Active' ? 'bg-emerald-600' : 'bg-slate-400'
            }`}
          />
          <span>{statusDisplay}</span>
        </span>
      </div>

      {/* Grid of DIO Data Metrics */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
        <div className="bg-surface p-2 rounded border border-borderLine-subtle">
          <span className="text-[10px] text-content-muted block">
            {language === 'mr' ? 'प्रलंबित प्रसिद्धी' : 'Pending Releases'}
          </span>
          <span className="font-mono font-bold text-content-primary text-sm">
            {dioInfo.pendingReleases}
          </span>
        </div>
        <div className="bg-surface p-2 rounded border border-borderLine-subtle">
          <span className="text-[10px] text-content-muted block">
            {language === 'mr' ? 'स्थानिक सूचना' : 'Local Alerts'}
          </span>
          <span className="font-mono font-bold text-content-primary text-sm flex items-center gap-1">
            {dioInfo.localAlerts > 0 ? (
              <span className="text-content-primary font-bold flex items-center gap-1.5">
                <span className="w-1.5 h-1.5 rounded-full bg-red-600 inline-block" />
                <span>
                  {dioInfo.localAlerts} {language === 'mr' ? 'सक्रिय' : 'Active'}
                </span>
              </span>
            ) : (
              `0 ${language === 'mr' ? 'सक्रिय' : 'Active'}`
            )}
          </span>
        </div>
        <div className="bg-surface p-2 rounded border border-borderLine-subtle">
          <span className="text-[10px] text-content-muted block">
            {language === 'mr' ? 'जिल्हा सीपीआय' : 'District CPI'}
          </span>
          <span className="font-mono font-bold text-content-primary text-sm">
            {displayValue(cpi, language)}
          </span>
        </div>
        <div className="bg-surface p-2 rounded border border-borderLine-subtle">
          <span className="text-[10px] text-content-muted block">
            {language === 'mr' ? 'शेवटचे डेस्क सिंक' : 'Last Desk Sync'}
          </span>
          <span className="font-mono text-content-primary text-xs flex items-center gap-1 mt-0.5">
            <MaterialIcon name="schedule" size="xs" className="text-content-muted" />
            <span>{lastActiveDisplay}</span>
          </span>
        </div>
      </div>

      {/* Contact & Actions Row */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 pt-1 border-t border-borderLine-subtle text-xs">
        <div className="flex items-center gap-3 text-[11px] text-content-secondary">
          <span className="flex items-center gap-1">
            <MaterialIcon name="call" size="xs" className="text-content-muted" />
            <span className="font-mono">{dioInfo.phone}</span>
          </span>
          <span className="flex items-center gap-1">
            <MaterialIcon name="mail" size="xs" className="text-content-muted" />
            <span className="font-mono">{dioInfo.email}</span>
          </span>
        </div>

        <NotConnectedButton className="flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-semibold bg-gov-primary text-white">
          <MaterialIcon name="send" size="xs" />
          <span>{language === 'mr' ? 'डीआयओला विचारणा पाठवा' : 'Dispatch Query to DIO'}</span>
        </NotConnectedButton>
      </div>
    </div>
  );
};
