import { NextRequest, NextResponse } from 'next/server';
import { getServerIncidents, updateServerIncidentAction } from '@/lib/serverData';
import { getSessionUser } from '@/lib/sessionUser';

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  try {
    const user = await getSessionUser(request);
    if (!user) {
      return NextResponse.json({ success: false, message: 'Please sign in.' }, { status: 401 });
    }

    const { id } = await params;
    const { action } = await request.json();

    if (!user.canAuthorizeRebuttals) {
      return NextResponse.json(
        {
          success: false,
          message: 'Permission Denied: District Collector or DG State Admin clearance required to authorize official government rebuttals.',
        },
        { status: 403 }
      );
    }

    if (!['authorize', 'issue_advisory', 'request_edits'].includes(action)) {
      return NextResponse.json(
        { success: false, message: 'Invalid action type.' },
        { status: 400 }
      );
    }

    const incident = getServerIncidents().find((item) => item.id === id);
    if (incident && user.role !== 'dg_admin' && incident.district !== user.district) {
      return NextResponse.json(
        { success: false, message: 'Permission Denied: This incident is outside your district.' },
        { status: 403 }
      );
    }

    const updated = updateServerIncidentAction(
      id,
      action as 'authorize' | 'issue_advisory' | 'request_edits',
      user
    );

    if (!updated) {
      return NextResponse.json(
        { success: false, message: 'Incident not found.' },
        { status: 404 }
      );
    }

    return NextResponse.json({
      success: true,
      message:
        'Updated on this sample incident only. Nothing has been published or sent to media houses.',
      data: updated,
    });
  } catch (error) {
    console.error('Incident update failed:', error);
    return NextResponse.json(
      { success: false, message: 'Server error updating incident.' },
      { status: 500 }
    );
  }
}
