import CoreCreator from './client';

export default async function CorePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CoreCreator projectId={id} />;
}
