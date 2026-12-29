using Demo.Entities;

namespace Demo.Maps;

public class JobMap : EntityTypeConfiguration<Job>
{
    public JobMap()
    {
        ToTable("Job", "external");
    }
}
