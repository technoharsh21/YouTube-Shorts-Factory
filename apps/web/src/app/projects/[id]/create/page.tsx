import ProjectEntry from '../entry';

export default async function ProjectCreateShortPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <ProjectEntry projectId={id} />;
}
