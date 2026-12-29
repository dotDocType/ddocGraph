namespace Demo.Sql;

public class InsertSelect
{
    public async Task Copy()
    {
        await _db.ExecuteAsync("INSERT INTO dbo.Destino (X, Y) SELECT X, Y FROM dbo.Origem WHERE Z = @p0");
    }
}
