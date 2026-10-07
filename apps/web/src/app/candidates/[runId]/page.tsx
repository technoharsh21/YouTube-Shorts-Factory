import CandidateRunClient from './client';

export default async function CandidateRunPage({
  params,
}: {
  params: Promise<{ runId: string }>;
}) {
  const { runId } = await params;
  return <CandidateRunClient runId={runId} />;
}
