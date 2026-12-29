namespace Demo.Sql;

public class CteSelect
{
    public async Task Load()
    {
        await _db.QueryAsync<int>("WITH recentes AS (SELECT Id FROM dbo.Pedido) SELECT * FROM recentes r JOIN dbo.Item i ON i.Id = r.Id");
    }
}
