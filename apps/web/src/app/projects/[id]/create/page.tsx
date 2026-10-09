import Wizard from '@/components/wizard';

export default async function ProjectCreateShortPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <Wizard projectId={id} />;
}
