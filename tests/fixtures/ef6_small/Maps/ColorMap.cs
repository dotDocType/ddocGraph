using Demo.Entities;

namespace Demo.Maps;

public class ColorMap : EntityTypeConfiguration<Color>
{
    public ColorMap()
    {
        ToTable("Color");
    }
}
