'use client';

import React from 'react';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { LeadershipMessagesSection } from './LeadershipMessagesSection';
import { LiveStreamingLinkSection } from './LiveStreamingLinkSection';

export const CommandCenterRightSection: React.FC = () => {
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-xs font-bold text-content-secondary uppercase tracking-wider">
          Executive Directives & State Broadcast Feed
        </h3>
        <SampleDataBadge />
      </div>

      {/* DG and Director messages */}
      <LeadershipMessagesSection />

      {/* Live streaming Link */}
      <LiveStreamingLinkSection />
    </div>
  );
};
